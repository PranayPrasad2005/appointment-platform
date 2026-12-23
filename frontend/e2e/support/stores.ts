/** A direct connection to the end-to-end Redis, for what no screen offers. */
import { createClient } from "redis";

import { REDIS_URL } from "./env";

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
