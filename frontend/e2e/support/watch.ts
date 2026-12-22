/**
 * Watches every page of the browser contexts it is attached to, and reports
 * what the user would never see but a test must not ignore:
 *
 * - Content-Security-Policy violations (the securitypolicyviolation event);
 * - uncaught exceptions;
 * - console errors;
 * - failed requests: any response with a status of 400 or more.
 *
 * Some journeys fail a request on purpose, and Chromium logs a console error
 * for each. A test declares those with expectFailure(method, path, status).
 * There is no list shared by all tests: an undeclared failure is a problem,
 * and so is a declared one that never happens (the test no longer tests it).
 */
import type { BrowserContext, ConsoleMessage, Response } from "@playwright/test";

interface Failure {
  method: string;
  path: string;
  status: number;
}

const RESOURCE_ERROR = /^Failed to load resource: the server responded with a status of (\d+)/;

const describe = (f: Failure) => `${f.method} ${f.path} ${f.status}`;

export class Watch {
  private readonly expected: Failure[] = [];
  private readonly failures: (Failure & { url: string })[] = [];
  private readonly resourceErrors: { url: string; status: number }[] = [];
  private readonly errors: string[] = [];

  /** This test makes this request fail with this status. Path without host or query, exactly. */
  expectFailure(method: string, path: string, status: number): void {
    this.expected.push({ method, path, status });
  }

  async attach(context: BrowserContext): Promise<void> {
    await context.exposeBinding("__reportCspViolation", ({ page }, detail: string) => {
      this.errors.push(`CSP violation on ${page.url()}: ${detail}`);
    });
    // Runs before any script of the page, in every page and frame.
    await context.addInitScript(() => {
      document.addEventListener("securitypolicyviolation", (event) => {
        const report = (window as unknown as { __reportCspViolation(detail: string): void }).__reportCspViolation;
        report(`${event.effectiveDirective} blocked ${event.blockedURI || "inline"} (${event.sourceFile}:${event.lineNumber})`);
      });
    });
    context.on("weberror", (error) => this.errors.push(`Uncaught exception: ${error.error().stack ?? error.error().message}`));
    context.on("console", (message) => this.onConsole(message));
    context.on("response", (response) => this.onResponse(response));
  }

  private onConsole(message: ConsoleMessage) {
    if (message.type() !== "error") return;
    const url = message.location().url;
    const status = RESOURCE_ERROR.exec(message.text())?.[1];
    if (status) this.resourceErrors.push({ url, status: Number(status) });
    else this.errors.push(`Console error on ${message.page()?.url() ?? "a closed page"}: ${message.text()}`);
  }

  private onResponse(response: Response) {
    if (response.status() < 400) return;
    const url = response.url();
    this.failures.push({ method: response.request().method(), path: new URL(url).pathname, status: response.status(), url });
  }

  /** Everything wrong so far. Call it once the test is over. */
  problems(): string[] {
    const same = (a: Failure, b: Failure) => a.method === b.method && a.path === b.path && a.status === b.status;
    const undeclared = this.failures.filter((f) => !this.expected.some((e) => same(e, f)));
    const missing = this.expected.filter((e) => !this.failures.some((f) => same(e, f)));
    // Chromium's message has no method; the response it belongs to does, and was checked above.
    const orphans = this.resourceErrors.filter((r) => !this.failures.some((f) => f.url === r.url && f.status === r.status));
    return [
      ...this.errors,
      ...undeclared.map((f) => `Undeclared failed request: ${describe(f)}`),
      ...missing.map((e) => `Declared failure never happened: ${describe(e)}`),
      ...orphans.map((r) => `Console error: failed to load ${r.url} (${r.status})`),
    ];
  }
}
