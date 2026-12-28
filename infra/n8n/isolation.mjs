// What can the n8n container reach? Only internal-api:8001. Runs inside it:
//
//   Get-Content infra/n8n/isolation.mjs | docker compose exec -T n8n node --input-type=module - 172.18.0.3:5432
//
// Tries Postgres, Redis and the public API by name and through this computer, the
// internet, and any address given as an argument: the containers' own IP addresses,
// which work even without a name. Exits with 1 if anything is not as it should be.
import dns from "node:dns/promises";
import net from "node:net";

const HOSTS = ["host.docker.internal", "gateway.docker.internal", "192.168.65.254", "172.17.0.1"];
const PORTS = { postgres: 5432, redis: 6379, api: 8000 };

const forbidden = [
  ...Object.entries(PORTS).map(([name, port]) => `${name}:${port}`),
  ...HOSTS.flatMap((host) => Object.values(PORTS).map((port) => `${host}:${port}`)),
  "1.1.1.1:443",
  "docs.n8n.io:443",
  ...process.argv.slice(2),
];

// Looking a name up and connecting have a time limit each: a slow lookup must not pass
// for a closed door. internal-api goes the same way, which proves that this way works.
const resolver = new dns.Resolver({ timeout: 3000, tries: 1 });
const lookup = (host) => (net.isIP(host) ? host : resolver.resolve4(host).then((found) => found[0], () => null));

async function reach(address) {
  const [name, port] = address.split(":");
  const host = await lookup(name);
  if (!host) return "has no address here";
  return new Promise((resolve) => {
    const socket = net.connect({ host, port: Number(port) });
    const done = (result) => { socket.destroy(); resolve(result); };
    socket.setTimeout(3000, () => done("does not answer"));
    socket.on("connect", () => done("ANSWERS")).on("error", (error) => done(`cannot be reached (${error.code})`));
  });
}

let failed = false;
const report = (ok, line) => { failed ||= !ok; console.log(`${ok ? "ok  " : "FAIL"}  ${line}`); };

const [allowed, ...others] = await Promise.all(["internal-api:8001", ...forbidden].map(reach));
report(allowed === "ANSWERS", `internal-api:8001 ${allowed}`);
forbidden.forEach((address, i) => report(others[i] !== "ANSWERS", `${address} ${others[i]}`));
const ours = Object.keys(process.env).filter((name) => !name.startsWith("N8N_") && /DATABASE|REDIS|SECRET|RESEND|EMAIL/.test(name));
report(ours.length === 0, `none of our settings in its environment${ours.length ? `: ${ours}` : ""}`);
process.exit(failed ? 1 : 0);
