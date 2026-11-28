// DocWriter's own browser tests: its panel, on its own origin, connected to Galaxia by its panel kit (Galaxia.connect)
// -- opened on a folder of the test's with the test home's Claude Code actor as its agent: drawn in the dashboard's
// theme; its document typed in, and the change kept in its file; a change of that file on disk (an actor's, say) told
// to the panel by its backend (panels.tell, which the panel takes with ui.onMessage) and folded into the document; its
// page joined from its panel (galaxia.request names it) and let go as the panel closes (panels.on_close).
// Galaxia's helpers (./galaxia: test with its checks, the test home and its actors) are linked in by
// playwright.config.ts.
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import type {
  APIRequestContext,
  FrameLocator,
  Locator,
  Page,
} from "@playwright/test";
import {
  appOrigin,
  atEnd,
  caretAt,
  closePanel,
  expect,
  test,
} from "./galaxia/test";
import * as galaxia from "./galaxia/test";
import { CLAUDE, GATHERER, openActor } from "./galaxia/home";
import { pickTheme } from "./galaxia/app-panels";

// The apps' frames in one process in Chrome (Galaxia's oneProcess): closePanel's hover goes from the page into the
// Sidebar's frame -- the list, where Galaxia draws it -- and on to its card's popup, which Playwright's pointer does not
// carry across processes. A Galaxia from before the Sidebar ships none, and needs none: its list is the page's own.
(galaxia as { oneProcess?: () => void }).oneProcess?.();

const DRAFT = "# Title\n\nBody.\n";
/** DocWriter's themes' backgrounds (its themes.ts's --bg), of the two the dashboard has. */
const BG = { light: "#ffffff", dark: "#0f0f0f" };

/** A folder of the test's with a draft in it, removed after the test. */
function folder(): { root: string; draft: string } {
  const root = fs.realpathSync(
    fs.mkdtempSync(path.join(os.tmpdir(), "docwriter-e2e-")),
  );
  const draft = path.join(root, "draft.md");
  fs.writeFileSync(draft, DRAFT);
  atEnd(async () => fs.rmSync(root, { recursive: true, force: true }));
  return { root, draft };
}

/** The channel of the test home's actor whose row in the list shows `name`. */
async function channelOf(
  request: APIRequestContext,
  name: string,
): Promise<string> {
  type Home = {
    gatherers: {
      name: string;
      agents: { channel: string; name?: { text?: string } | null }[];
    }[];
  };
  const home = (await (await request.get("/api/home")).json()) as Home;
  const agent = home.gatherers
    .find((g) => g.name === GATHERER)
    ?.agents.find((a) => a.name?.text === name);
  expect(agent, `${name}: in the test home`).toBeTruthy();
  return agent!.channel;
}

/** A DocWriter opened on `root` with the Claude Code actor attached to it -- its agent, so its page has one to work
 * with (never run here) -- `draft.md` open in it as a tab, and the actor's task shown: the DocWriter's pane above its
 * Chat. The pane, its panel (once its document is drawn), and the DocWriter's instance. */
async function openDocWriter(
  page: Page,
  root: string,
): Promise<{ pane: Locator; panel: FrameLocator; instance: string }> {
  const channel = await channelOf(page.request, CLAUDE);
  const opened = await page.request.post("/api/apps/open", {
    data: { app: "docwriter", gatherer: GATHERER, folder: root, channel },
  });
  expect(opened.ok(), await opened.text()).toBe(true);
  const instance = ((await opened.json()) as { id: string }).id;
  const tab = await page.request.post(
    `${appOrigin("docwriter")}/api/w/${GATHERER}/${instance}/api/tabs`,
    {
      data: { id: "draft.md" },
      headers: { Origin: appOrigin("docwriter") }, // as its own panel asks its backend
    },
  );
  expect(tab.ok(), await tab.text()).toBe(true);
  await openActor(page, CLAUDE);
  const pane = page.locator("#top-row > .app-pane[data-app=docwriter]");
  await expect(pane).toHaveCount(1);
  const panel = pane.frameLocator("iframe");
  await expect(panel.locator(".ProseMirror")).toContainText("Body.");
  return { pane, panel, instance };
}

/** The draft's paragraph that holds `text`. */
const paragraph = (panel: FrameLocator, text: string) =>
  panel.locator(".ProseMirror p", { hasText: text });

test("its panel connects on its own origin and draws its document, in the dashboard's theme as it changes", async ({
  page,
}) => {
  const { root } = folder();
  const { pane, panel } = await openDocWriter(page, root);
  expect(await pane.locator("iframe").getAttribute("src")).toMatch(
    new RegExp(`^${appOrigin("docwriter")}/\\?`),
  );
  await expect(panel.locator(".ProseMirror")).toContainText("Title");
  // DocWriter's theme of the dashboard's name (light or dark), as the panel kit tells it (ui.theme): its background
  const bg = () =>
    panel
      .locator("html")
      .evaluate((el) => getComputedStyle(el).getPropertyValue("--bg").trim());
  const mode = await page.locator("html").getAttribute("data-theme");
  await expect.poll(bg).toBe(mode === "light" ? BG.light : BG.dark);
  await pickTheme(page, mode === "light" ? "dark" : "light"); // the dashboard's theme changed: DocWriter's with it
  await expect.poll(bg).toBe(mode === "light" ? BG.dark : BG.light);
});

test("the author types in its document, and the change is kept in its file", async ({
  page,
}) => {
  const { root, draft } = folder();
  const { panel } = await openDocWriter(page, root);
  const body = paragraph(panel, "Body.");
  await body.click();
  await caretAt(body, true);
  await page.keyboard.type(" Typed here.");
  await expect(body).toHaveText("Body. Typed here.");
  await expect
    .poll(() => fs.readFileSync(draft, "utf8"), { timeout: 10_000 })
    .toBe("# Title\n\nBody. Typed here.\n");
});

test("a change of its file on disk reaches the panel from its backend, and is folded into the document", async ({
  page,
}) => {
  const { root, draft } = folder();
  const { panel } = await openDocWriter(page, root);
  fs.writeFileSync(draft, "# Title\n\nAn actor's change.\n"); // as an agent's own tools would
  await expect(paragraph(panel, "An actor's change.")).toHaveCount(1);
  await expect(paragraph(panel, "Body.")).toHaveCount(0);
});

test("its page joins from its panel, and is let go as the panel closes", async ({
  page,
}) => {
  const { root } = folder();
  const joined = page.waitForRequest(
    (r) => new URL(r.url()).pathname === "/api/page/join",
  );
  await page.route(/\/api\/page\/leave\?/, (r) => r.abort()); // its page says nothing as it goes
  const { pane, instance } = await openDocWriter(page, root);
  const join = await joined; // through the panel kit: its instance in the query, its panel named
  expect(new URL(join.url()).searchParams.get("instance")).toBe(instance);
  expect(await join.headerValue("x-galaxia-panel")).toBeTruthy();
  const { conn } = join.postDataJSON() as { conn: string };
  const alive = async () => {
    const r = await page.request.post(
      `${appOrigin("docwriter")}/api/w/${GATHERER}/${instance}/page/alive`,
      { data: { conn }, headers: { Origin: appOrigin("docwriter") } },
    );
    return ((await r.json()) as { alive: boolean }).alive;
  };
  expect(await alive()).toBe(true);
  await closePanel(page, pane);
  await expect(pane).toHaveCount(0);
  await expect.poll(alive).toBe(false); // its panel gone: its page let go, whether or not it said so
});
