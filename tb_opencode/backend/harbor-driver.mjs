// Docker is used by the controller only. The SDK decides which tools may run.
import { randomUUID } from "node:crypto"
import { spawn } from "node:child_process"
import { Readable } from "node:stream"
import { pipeline } from "node:stream/promises"
import { fileURLToPath } from "node:url"

const limits = { file: 64 * 1024 * 1024, error: 64 * 1024 }
const supervisor = "/opt/opencode-fixture/container-process.py"
const helper = "/opt/opencode-fixture/container-files.py"

function exit(child) {
  return new Promise((resolve, reject) => {
    child.once("error", reject)
    child.once("close", (code, signal) => resolve({ code, signal: signal ?? undefined }))
  })
}

async function collect(stream, limit) {
  const chunks = []
  let size = 0
  for await (const chunk of stream) {
    size += chunk.length
    if (size > limit) throw new Error("Container response exceeds collection limit")
    chunks.push(chunk)
  }
  return Buffer.concat(chunks)
}

export function harborDriver({ containerID, make, FileError, endpoint = process.env.DOCKER_HOST, onTransportFailure = () => {}, spawnProcess = spawn, brokerSocket }) {
  if (!/^[a-f0-9]{64}$/.test(containerID)) throw new Error("Expected full container ID")
  const dockerArgs = endpoint ? ["--host", endpoint] : []
  function broker(operation, stdio = ["pipe", "pipe", "pipe"]) {
    if (dead && operation.kind !== "kill") throw new Error("Harbor driver is closed")
    return spawnProcess(process.execPath, [
      fileURLToPath(new URL("./broker-client.mjs", import.meta.url)), brokerSocket,
      Buffer.from(JSON.stringify(operation)).toString("base64url"),
    ], { stdio, env: { PATH: "/usr/local/bin:/usr/bin:/bin", OPENCODE_BROKER_KEY: process.env.OPENCODE_BROKER_KEY } })
  }
  let dead = false
  const active = new Set()
  let stopping
  const destroyOnInterrupt = () => {
    dead = true
    return stopping ??= (async () => {
      const kill = brokerSocket ? broker({ kind: "kill" }, ["ignore", "ignore", "ignore"])
        : spawnProcess("docker", [...dockerArgs, "kill", containerID], { stdio: "ignore" })
      const result = await exit(kill)
      if (result.code !== 0) throw new Error("Could not stop isolated Harbor container")
    })()
  }
  function start(cwd, command, args, env = {}) {
    if (dead) throw new Error("Harbor driver is closed")
    if (!cwd?.startsWith("/") || !command || command.startsWith("-"))
      throw new Error("Invalid target working directory or executable")
    const environment = { PATH: "/usr/local/bin:/usr/bin:/bin", ...env }
    const assignments = Object.entries(environment).flatMap(([name, value]) => {
      if (!/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) throw new Error("Invalid environment key")
      if (name.startsWith("DOCKER_")) return []
      return value === undefined ? [] : [`${name}=${value}`]
    })
    return spawnProcess("docker", [
      ...dockerArgs, "exec", "-i", "--workdir", cwd, containerID, "/usr/bin/env", "-i", "--",
      ...assignments, command, ...args,
    ], { stdio: ["pipe", "pipe", "pipe"] })
  }

  async function file(op, path, args = [], input) {
    if (!path.startsWith("/") || (op === "move" && !args[0].startsWith("/")))
      throw new Error("File operations require absolute paths")
    const child = brokerSocket ? broker({ kind: "file", op, path, args })
      : start("/app", "/usr/bin/python3", [helper, op, path, ...args])
    const finished = exit(child)
    child.stdin.on("error", () => {}) // The remote helper can reject before consuming input.
    child.stdin.end(input)
    let result, stdout, stderr
    try {
      [result, stdout, stderr] = await Promise.all([
        finished, collect(child.stdout, limits.file), collect(child.stderr, limits.error),
      ])
    } catch (error) {
      onTransportFailure({operation:op})
      await destroyOnInterrupt()
      throw error
    }
    if (result.code === 44) throw new FileError.NotFound({ path })
    if (result.code === 45) throw new FileError.WrongKind({ path, actual: stderr.toString().trim() })
    if (result.code === 46) throw new Error("Task filesystem: " + stderr.toString().trim())
    if (result.code !== 0) {
      onTransportFailure({operation:op, code:result.code})
      throw new Error(`Container ${op} failed (exit ${result.code}): ${stderr}`)
    }
    return stdout
  }

  async function control(mode, token) {
    const proc = brokerSocket ? broker({ kind: mode, token })
      : start("/app", "/usr/bin/python3", [supervisor, mode, token])
    proc.stdin.end()
    const timer = setTimeout(() => proc.kill(), 2500)
    try {
      const [status] = await Promise.all([
        exit(proc), collect(proc.stdout, limits.error), collect(proc.stderr, limits.error),
      ])
      if (status.code !== 0) throw new Error(`Command supervisor ${mode} failed`)
    } finally {
      clearTimeout(timer)
    }
  }

  function decode(operation, data) {
    try { return JSON.parse(data.toString()) }
    catch { onTransportFailure({operation, reasonCode:"invalid_file_response"}); throw new Error("Malformed file response") }
  }
  return make({
    options: { shell: "sh", home: "/app", rg: "/opt/opencode-fixture/rg" },
    files: {
      stat: async (path) => decode("stat", await file("stat", path)),
      list: async (path) => decode("list", await file("list", path)),
      read: async (path, range) => {
        if (range && (![range.offset, range.length].every(Number.isSafeInteger)
            || range.offset < 0 || range.length < 0 || !Number.isSafeInteger(range.offset + range.length)))
          throw new Error("Invalid read range")
        const data = await file("read", path, range ? [String(range.offset), String(range.length)] : [])
        const end = data.indexOf(10)
        if (end < 0) { onTransportFailure({operation:"read",reasonCode:"missing_metadata"}); throw new Error("Missing file metadata header") }
        return { info: decode("read", data.subarray(0, end)), bytes: data.subarray(end + 1) }
      },
      write: async (path, bytes) => { await file("write", path, [], bytes) },
      append: async (path, bytes) => { await file("append", path, [], bytes) },
      remove: async (path) => { await file("remove", path) },
      move: async (from, to) => { await file("move", from, [to]) },
      mkdir: async (path) => { await file("mkdir", path) },
    },
    exec: async ({ command, args, cwd, env, signal, stdin }) => {
      signal.throwIfAborted()
      if (!command || command.startsWith("-")) throw new Error("Invalid target executable")
      // The SDK can resolve the search primitive as a bare argv[0] even
      // with options.rg set. Bind only the driver's direct search spawn.
      if (command === "rg") command = "/opt/opencode-fixture/rg"
      const token = randomUUID().replaceAll("-", "")
      const taskEnv = Object.fromEntries(Object.entries(env ?? {}).filter(([key, value]) =>
        value !== undefined && !key.startsWith("DOCKER_")))
      const child = brokerSocket ? broker({ kind: "run", token, command, args, cwd, env: taskEnv })
        : start("/app", "/usr/bin/python3", [supervisor, "run", token, cwd, command, ...args], env)
      let settled = false
      let cancel
      const processExit = exit(child)
      const stop = () => {
        if (settled) return Promise.resolve()
        return cancel ??= control("cancel", token).catch(async (error) => {
          onTransportFailure({operation:"cancel", operationID:token})
          await destroyOnInterrupt()
          throw error
        })
      }
      const abort = () => { void boundedStop().catch(() => {}) }
      const exitCode = processExit.then(async (status) => {
        settled = true
        if (cancel) await cancel
        await control("verify", token)
        return status
      }).catch(async (error) => {
        onTransportFailure({operation:"verify", operationID:token})
        await destroyOnInterrupt()
        throw error
      }).finally(() => {
        settled = true
        signal.removeEventListener("abort", abort)
        active.delete(boundedStop)
      })
      // No process exit or cleanup ack after cancellation means containment failed.
      const boundedStop = async () => {
        await stop()
        let timer
        try {
          await Promise.race([exitCode, new Promise((_, reject) => {
            timer = setTimeout(() => reject(new Error("Command did not reap after cancellation")), 5000)
          })])
        } catch (error) {
          onTransportFailure({operation:"reap", operationID:token})
          await destroyOnInterrupt()
          throw error
        } finally {
          clearTimeout(timer)
        }
      }
      active.add(boundedStop)
      signal.addEventListener("abort", abort, { once: true })
      if (signal.aborted) abort()
      if (stdin === "ignore") child.stdin.end()
      else void pipeline(Readable.fromWeb(stdin), child.stdin).catch(() => {})
      return { pid: child.pid ?? 0, stdout: Readable.toWeb(child.stdout),
        stderr: Readable.toWeb(child.stderr), exitCode, kill: boundedStop }
    },
    close: async () => {
      try {
        await Promise.all([...active].map((stop) => stop()))
      } finally {
        dead = true
      }
    },
  })
}
