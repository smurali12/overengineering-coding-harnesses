// Process adapter: keeps the SDK driver's streaming and exit status contract.
import { request } from "node:http"

const [socketPath, operation] = process.argv.slice(2)
const outgoing = request({ socketPath, path: "/", method: "POST", headers: { "x-operation": operation, "x-broker-key": process.env.OPENCODE_BROKER_KEY ?? "" } })
outgoing.on("error", () => { process.exitCode = 125 })
outgoing.on("response", async (res) => {
  try {
    if (res.statusCode !== 200) throw new Error("Broker rejected operation")
    let pending = Buffer.alloc(0)
    let status
    for await (const chunk of res) {
      pending = Buffer.concat([pending, chunk])
      while (pending.length >= 5) {
        const channel = pending[0]
        const length = pending.readUInt32BE(1)
        if (length > 1_048_576 || status !== undefined) throw new Error("Malformed broker response")
        if (pending.length < 5 + length) break
        const body = pending.subarray(5, 5 + length)
        pending = pending.subarray(5 + length)
        if (channel === 0 && length === 1) status = body[0]
        else if (channel === 1 || channel === 2)
          await new Promise((resolve, reject) => (channel === 1 ? process.stdout : process.stderr)
            .write(body, (error) => error ? reject(error) : resolve()))
        else throw new Error("Invalid broker channel")
      }
    }
    if (status === undefined || pending.length) throw new Error("Incomplete broker response")
    process.exitCode = status
  } catch {
    process.exitCode = 125
  } finally {
    process.stdin.destroy()
    if (!outgoing.writableEnded) outgoing.end()
  }
})
outgoing.flushHeaders()
process.stdin.pipe(outgoing)
