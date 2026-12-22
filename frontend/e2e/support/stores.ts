/** Direct connections to the end-to-end Redis and PostgreSQL, for what no screen offers. */
import { Client } from "pg";
import { createClient } from "redis";

import { APP_DATABASE_URL, REDIS_URL } from "./env";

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

/**
 * Make a user an owner of a second business.
 *
 * TEMPORARY: nothing in the product can do this until the invite flow exists;
 * then the test must invite and accept instead (see UNDERSTANDING.md). The row
 * is written as app_user with the tenant set, so row-level security applies
 * exactly as it will to the real thing.
 */
export async function addOwnerMembership(tenantId: string, userId: string): Promise<void> {
  const client = new Client({ connectionString: APP_DATABASE_URL.replace("postgresql+psycopg:", "postgresql:") });
  await client.connect();
  try {
    await client.query("BEGIN");
    await client.query("SELECT set_config('app.tenant_id', $1, true)", [tenantId]);
    await client.query("INSERT INTO memberships (tenant_id, user_id, role) VALUES ($1, $2, 'owner')", [tenantId, userId]);
    await client.query("COMMIT");
  } finally {
    await client.end();
  }
}
