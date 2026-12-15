import http from 'node:http'

const upstream = new URL('http://127.0.0.1:18107')
let cut = false
const server = http.createServer((incoming, outgoing) => {
  const isExecution = incoming.method === 'POST' &&
    /^\/api\/v27\/runs\/[^/?]+\/execute$/.test(incoming.url)
  if (isExecution) console.log("execute cursor=" + (incoming.headers["last-event-id"] || "none"))
  const client = http.request(new URL(incoming.url, upstream), {
    method: incoming.method, headers: { ...incoming.headers, host: upstream.host },
  }, response => {
    outgoing.writeHead(response.statusCode, response.headers)
    let seen = ''
    response.on('data', chunk => {
      if (outgoing.destroyed) return
      outgoing.write(chunk)
      if (!isExecution || cut || response.statusCode !== 200 ||
          !response.headers['content-type']?.startsWith('text/event-stream')) return
      seen = (seen + chunk.toString('utf8')).slice(-65536)
      if (/^id: 3\r?$/m.test(seen)) {
        console.log("cut after forwarding event 3")
        cut = true
        setTimeout(() => { outgoing.end(); client.destroy() }, 250)
      }
    })
    response.on('end', () => outgoing.end())
    response.on('error', () => outgoing.destroy())
  })
  client.on('error', () => {
    if (!outgoing.headersSent) outgoing.writeHead(502)
    outgoing.end()
  })
  outgoing.on('close', () => client.destroy())
  incoming.pipe(client)
})
server.listen(18110, '127.0.0.1')
