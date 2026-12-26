/** Direct access to the end-to-end Redis and database, for what no screen offers. */
import { spawnSync } from "node:child_process";

import { createClient } from "redis";

import { BACKEND_DIR, OWNER_DATABASE_URL, pythonPath, REDIS_URL } from "./env";

async function connect() {
  const client = createClient({ url: REDIS_URL });
  client.on("error", (error) => console.error("redis:", error));
  await client.connect();
  return client;
}

let connection: ReturnType<typeof connect> | undefined;
const redis = () => (connection ??= connect());

export async function closeRedis(): Promise<void> {
  const open = connection;
  connection = undefined;
  if (open) await (await open).close();
}

/** Forget what earlier tests counted. The limits themselves stay as in production. */
export async function clearRateLimits(): Promise<void> {
  const client = await redis();
  const keys: string[] = [];
  for await (const batch of client.scanIterator({ MATCH: "rl:*", COUNT: 500 })) keys.push(...batch);
  if (keys.length) await client.del(keys);
}

/** Move a booking to an hour ago: the API books only in the future, and marking needs a visit that started. */
export function makeBookingPast(bookingId: string): void {
  const code = [
    "import sys; from sqlalchemy import create_engine, text",
    "with create_engine(sys.argv[1]).begin() as c:",
    "    r = c.execute(text(\"UPDATE bookings SET start_at = now() - interval '1 hour', end_at = now() - interval '15 minutes', \"",
    "        \"blocks_until = now() - interval '15 minutes' WHERE id = :id\"), {'id': sys.argv[2]})",
    "    assert r.rowcount == 1",
  ].join("\n");
  const result = spawnSync(pythonPath(), ["-c", code, OWNER_DATABASE_URL, bookingId], { cwd: BACKEND_DIR, encoding: "utf8" });
  if (result.status !== 0) throw new Error(`makeBookingPast: ${result.stderr}`);
}

export interface Email {
  to: string;
  subject: string;
  text: string;
}

/** The emails "sent" to an address so far, oldest first (TestOutboxProvider in the backend). */
export async function emailsTo(address: string): Promise<Email[]> {
  const stored = await (await redis()).lRange(`test:outbox:${address.toLowerCase()}`, 0, -1);
  return stored.map((text) => JSON.parse(text) as Email);
}
