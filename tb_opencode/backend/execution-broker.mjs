// Trusted process. Only this process holds the Docker endpoint.
import { spawn } from "node:child_process"
import { timingSafeEqual } from "node:crypto"
import { createServer } from "node:http"
import { chmodSync } from "node:fs"
import { once } from "node:events"
import { pathToFileURL } from "node:url"

const helper = "/opt/opencode-fixture/container-files.py"
const supervisor = "/opt/opencode-fixture/container-process.py"
const sane = (value) => typeof value === "string" && !value.includes("\0")
const absolute = (value) => sane(value) && value.startsWith("/")
const fileOps = new Map([["stat", [0]], ["list", [0]], ["read", [0, 2]], ["write", [0]],
  ["append", [0]], ["remove", [0]], ["move", [1]], ["mkdir", [0]]])

export function dockerCommand(id, request) {
  if (!/^[a-f0-9]{64}$/.test(id)) throw new Error("Invalid fixed task ID")
  const keys = (...allowed) => Object.keys(request).every((key) => allowed.includes(key))
  const exec = (cwd, env, executable, args) => ["exec", "-i", "--workdir", cwd, id,
    "/usr/bin/env", "-i", "--", "PATH=/usr/local/bin:/usr/bin:/bin", ...env, executable, ...args]
  if (request.kind === "kill" && keys("kind")) return ["kill", id]
  if (request.kind === "file" && keys("kind", "op", "path", "args")) {
    const { op, path, args } = request
    if (!absolute(path) || !Array.isArray(args) || !fileOps.get(op)?.includes(args.length) ||
        (op === "move" && !absolute(args[0])) ||
        (op === "read" && args.some((arg) => typeof arg !== "string" || !/^\d{1,16}$/.test(arg))))
      throw new Error("Invalid file request")
    return exec("/app", [], "/opt/opencode-fixture/python3", [helper, op, path, ...args])
  }
  const token = request.token
  if (typeof token !== "string" || !/^[a-f0-9]{32}$/.test(token)) throw new Error("Invalid command token")
  if (["cancel", "verify"].includes(request.kind) && keys("kind", "token"))
    return exec("/app", [], "/opt/opencode-fixture/python3", [supervisor, request.kind, token])
  if (request.kind === "run" && keys("kind", "token", "cwd", "command", "args", "env")) {
    const { cwd, command, args, env } = request
    if (!absolute(cwd) || !sane(command) || !command || /^[=-]/.test(command) ||
        !Array.isArray(args) || !args.every(sane) || !env || typeof env !== "object" || Array.isArray(env))
      throw new Error("Invalid process request")
    const assignments = Object.entries(env).map(([key, value]) => {
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(key) || !sane(value) ||
          /^(DOCKER_|OPENAI_|CODEX_|OPENCODE_(?:FIXTURE_SECRET|BROKER_KEY)$)/.test(key)) throw new Error("Forbidden environment")
      return `${key}=${value}`
    })
    return exec("/app", assignments, "/opt/opencode-fixture/python3", [supervisor, "run", token, cwd, command, ...args])
  }
  throw new Error("Unknown broker operation")
}

export function makeBroker({ id, endpoint, key, spawnProcess = spawn, lifetime = 100_000, limit = 67_108_864, audit = (record) => console.log(JSON.stringify(record)) }) {
  if (!/^unix:\/\/\//.test(endpoint ?? "")) throw new Error("A trusted Unix Docker endpoint is required")
  if (!/^[a-f0-9]{64}$/.test(key ?? "")) throw new Error("Missing broker capability")
  let active = 0
  let sequence = 0
  let contained = false
  const invoke = (argv, options) => spawnProcess("docker", ["--host", endpoint, ...argv], options)
  function contain() {
    if (contained) return
    contained = true
    const child = invoke(["kill", id], { stdio: "ignore" })
    child.on("error", (error) => console.error("Emergency containment failed", error.message))
    child.on("close", (code) => { if (code !== 0) console.error("Emergency containment exit", code) })
  }
  return createServer({ maxHeaderSize: 64 * 1024 }, (req, res) => {
    const request = ++sequence
    const probe = ["controller-negative", "codemode-negative"].includes(req.headers["x-fixture-probe"])
      ? req.headers["x-fixture-probe"] : undefined
    const started = Date.now()
    let operationID, operationType
    const record = (event, dispatched, kind, details={}) => audit({ event, request, probe, dispatched, kind,
      operationID, operationType, ...(dispatched ? {time:Date.now(),duration_ms:Date.now()-started} : {}), ...details })
    const supplied = req.headers["x-broker-key"]
    if (typeof supplied !== "string" || !/^[a-f0-9]{64}$/.test(supplied) ||
        !timingSafeEqual(Buffer.from(supplied), Buffer.from(key))) {
      record("authentication_rejected", false)
      res.writeHead(401).end()
      return
    }
    if (contained || active >= 16) { record("unavailable", false); res.writeHead(503).end(); return }
    let argv, kind
    try {
      if (req.method !== "POST" || req.url !== "/" || typeof req.headers["x-operation"] !== "string")
        throw new Error("Invalid request")
      const operation = JSON.parse(Buffer.from(req.headers["x-operation"], "base64url"))
      argv = dockerCommand(id, operation)
      kind = operation.kind
      operationID = operation.token
      operationType = kind === "file" ? operation.op : kind==="run" ?
        (operation.command.endsWith("/rg") ? "search" : "process") : kind
    } catch {
      record("invalid_operation", false)
      res.writeHead(400).end()
      return
    }
    active++
    const child = invoke(argv, { stdio: ["pipe", "pipe", "pipe"] })
    child.once("spawn", () => record("operation_dispatched", true, kind))
    let finished = false
    let output = 0
    let input = 0
    const stop = (cause) => {
      if (finished) return
      finished = true
      record("containment", true, kind, {cause: typeof cause==="string" ? cause : "channel_closed"})
      contain()
      child.kill()
      res.destroy()
    }
    const timer = setTimeout(()=>stop("operation_deadline"), lifetime)
    res.on("close", stop)
    req.on("error", stop)
    child.stdin.on("error", () => {})
    req.on("data", (chunk) => {
      input += chunk.length
      if (input > limit) stop("input_limit")
    })
    req.pipe(child.stdin)
    res.writeHead(200)
    for (const [stream, channel] of [[child.stdout, 1], [child.stderr, 2]]) {
      stream.on("data", (chunk) => {
        output += chunk.length
        if (output > limit) { stop("output_limit"); return }
        const header = Buffer.alloc(5)
        header[0] = channel
        header.writeUInt32BE(chunk.length, 1)
        if (!res.write(Buffer.concat([header, chunk]))) {
          stream.pause()
          res.once("drain", () => stream.resume())
        }
      })
    }
    child.on("error", stop)
    child.on("close", (code) => {
      active--
      clearTimeout(timer)
      if (finished) return
      finished = true
      record("operation_finished", true, kind, {code, input, output})
      const trailer = Buffer.alloc(6)
      trailer.writeUInt32BE(1, 1)
      trailer[5] = code ?? 125
      res.end(trailer)
    })
  })
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [id, socket] = process.argv.slice(2)
  if (!/^[a-f0-9]{64}$/.test(id)) throw new Error("Expected a fixed task ID")
  // The controller owns the 1500 s deadline. A foreground timeout can
  // legitimately leave a background process running for more than 100 s.
  const broker = makeBroker({ id, lifetime: 1_525_000, endpoint: process.env.DOCKER_HOST, key: process.env.OPENCODE_BROKER_KEY })
  broker.listen(socket)
  await once(broker, "listening")
  chmodSync(socket, 0o660)
}
