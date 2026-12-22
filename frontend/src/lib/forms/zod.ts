/**
 * zod, set up for our Content-Security-Policy. Import `z` from here, never
 * from "zod" (ESLint checks it).
 *
 * To validate faster, zod 4 compiles object schemas with `new Function`, and
 * first tries whether it may. Our CSP forbids that (no 'unsafe-eval'): zod
 * notices and carries on without, but the browser has already reported a CSP
 * violation, on every page with a form. `jitless` skips the attempt. It must
 * be set before the first z.object(), which importing this module guarantees.
 */
import { z } from "zod";

z.config({ jitless: true });

export { z };
