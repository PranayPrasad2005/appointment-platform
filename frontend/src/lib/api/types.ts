/** Short names for the generated API types (schema.d.ts, from the backend's OpenAPI). */
import type { components, paths } from "./schema";

export type { paths };
export type Schemas = components["schemas"];
export type Session = Schemas["SessionOut"];
export type TenantChoice = Schemas["TenantOut"];
export type Me = Schemas["MeOut"];
