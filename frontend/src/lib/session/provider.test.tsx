// @vitest-environment node
import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";

import { useSession, useSessionController } from "./provider";

function Probe() {
  const session = useSession();
  const controller = useSessionController();
  return <p>{`${session.status}:${typeof controller.login}`}</p>;
}

describe("session hooks during server rendering", () => {
  it("render as loading instead of throwing (regression: /login answered 500)", () => {
    expect(renderToString(<Probe />)).toContain("loading:function");
  });

  it("refuse to run actions on the server", () => {
    function TryLogin() {
      const controller = useSessionController();
      let outcome = "ran";
      try {
        void controller.login("a@b.co", "x");
      } catch (error) {
        outcome = (error as Error).message;
      }
      return <p>{outcome}</p>;
    }
    expect(renderToString(<TryLogin />)).toContain("session actions run only in the browser");
  });
});
