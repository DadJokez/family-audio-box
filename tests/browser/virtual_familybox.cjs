// Run with Node, Playwright, Google Chrome, mpv, and the FamilyBox venv on PATH.
// The browser only contacts the disposable server started by this process.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { spawn, execFileSync } = require("node:child_process");
const { once } = require("node:events");
const { setTimeout: delay } = require("node:timers/promises");
const { chromium } = require("playwright");

const root = fs.mkdtempSync("/tmp/familybox-chrome-");
const mpv = process.env.FAMILYBOX_MPV_BINARY || "mpv";
const wrapper = path.join(root, "muted-mpv");
const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith("FAMILYBOX_")));
Object.assign(env, {
  PYTHONPATH: path.resolve(__dirname, "../../src"),
  FAMILYBOX_ROOT: root, FAMILYBOX_DEV_ENDPOINTS: "true", FAMILYBOX_HARDWARE: "fake",
  FAMILYBOX_MPV_BINARY: wrapper, FAMILYBOX_AUDIO: "mpv", FAMILYBOX_JSON_LOGS: "false",
  FAMILYBOX_WEB_HOST: "127.0.0.1", FAMILYBOX_LOG_LEVEL: "WARNING", TEST_MPV: mpv,
});
fs.writeFileSync(wrapper, '#!/bin/sh\nexec "$TEST_MPV" --no-config --mute=yes --no-video "$@"\n', {mode: 0o700});
let server, base, browser, page;
const errors = [];
let passes = 0;
const pass = (label) => console.log("PASS", ++passes, label);

async function start() {
  server = spawn("python", ["-m", "uvicorn", "familybox.main:app", "--host", "127.0.0.1",
    "--port", "0", "--no-access-log"], { env, cwd: root });
  base = await new Promise((resolve, reject) => {
    const timeout = setTimeout(() => reject(Error("Server did not start")), 15000);
    let output = "";
    server.stderr.on("data", data => {
      output += data;
      const started = output.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/);
      if (started) { clearTimeout(timeout); resolve(started[1]); }
      if (/ERROR|Traceback|unable to read mpv property/.test(data)) errors.push(String(data));
    });
    server.once("exit", () => { clearTimeout(timeout); reject(Error(output)); });
    server.once("error", reject);
  });
}
async function stop() {
  if (server?.pid && server.exitCode === null && server.signalCode === null) {
    const closed = once(server, "exit");
    server.kill("SIGINT");
    await closed;
  }
}

function silentTrack(name, seconds) {
  const filename = path.join(root, name);
  const mp3 = name.endsWith(".mp3");
  execFileSync(mpv, ["--no-config", "--no-video", "--length=" + seconds,
    "--oac=" + (mp3 ? "libmp3lame" : "aac"), "--of=" + (mp3 ? "mp3" : "ipod"),
    "--o=" + filename, "av://lavfi:anullsrc=r=44100:cl=mono"]);
  return filename;
}

const el = selector => page.locator(selector);
const button = name => page.getByRole("button", { name, exact: true });
const card = uid => el('[data-card="' + uid + '"]');
const status = async () => (await page.request.get(base + "/api/status")).json();
const go = async route => { await page.goto(base + route); };
const nav = async route => {
  await el('nav:visible a[href="' + route + '"]').click();
  await el('nav:visible a[href="' + route + '"][aria-current="page"]').waitFor();
};
async function until(check, description, timeout = 5500) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    if (await check()) return;
    await delay(70);
  }
  throw Error("Timed out waiting for " + description + " " + JSON.stringify(await status()));
}
const playing = async uid => {
  const state = await status();
  return state.nfc.uid === uid && state.playback.playing;
};
async function select(uid, key) {
  if (key) await card(uid).press(key);
  else await card(uid).click();
  await el('[data-shelf][aria-busy="false"]').waitFor();
  assert.equal(await el("[data-card-error]").isVisible(), false);
  assert.equal(await card(uid).getAttribute("aria-pressed"), "true");
  assert.equal(await el('[data-card][aria-pressed="true"]').count(), 1);
  const current = await status();
  assert.equal(current.nfc.uid, uid);
  assert.equal(await el("[data-reader]").innerText(), current.playback.title);
  return current.playback;
}
async function remove() {
  await button("Remove card").click();
  await el('[data-shelf][aria-busy="false"]').waitFor();
  const state = await status();
  assert.equal(state.nfc.uid, null);
  assert(state.playback.paused);
  assert(await button("Remove card").isDisabled());
  assert.equal(await el("[data-reader]").innerText(), "No card in place");
  return state.playback;
}
function atStart(playback, title) {
  assert.equal(playback.title, title);
  assert(playback.playing);
  assert.equal(playback.track_number, 1);
  assert(playback.position_seconds < 1.5, "Expected chapter one at zero, got " + playback.position_seconds);
}
async function control(action) {
  const request = page.waitForResponse(base + "/api/controls/" + action);
  const selector = action === "unmute" ? "mute" : action;
  await el('[data-player-dock] [data-action="' + selector + '"]').click();
  assert((await request).ok());
}
async function upload(title, files, cover) {
  await button("Import audio").click();
  await el("dialog [name=title]").fill(title);
  await el("dialog [name=audio_files]").setInputFiles(files);
  if (cover) await el("dialog [name=artwork]").setInputFiles(cover);
  await button("Import to box").click();
  await page.waitForURL("**?notice=*");
}
async function createCard() {
  const uid = await el('form[action="/tags/assign"] [name=uid]').inputValue();
  await button("Create virtual card").click();
  await page.waitForURL("**/tags?notice=assigned");
  assert(await el(".tag-row").filter({hasText: uid}).isVisible());
  return uid;
}

async function suite() {
  const long = [silentTrack("01 Opening.m4a", 28), silentTrack("02 Ending.m4b", 28)];
  const short = [silentTrack("2 Start.m4b", 3.5), silentTrack("10 End.mp3", 3.5)];
  const invalid = {name: "unsupported.txt", mimeType: "text/plain", buffer: Buffer.from("test")};
  const cover = {name: "art.png", mimeType: "image/png", buffer: Buffer.from(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=", "base64")};
  await start();
  browser = await chromium.launch({channel: "chrome", headless: true});
  console.log("Google Chrome", browser.version());
  const context = await browser.newContext({viewport: {width: 1366, height: 900}});
  context.setDefaultTimeout(5500);
  context.on("weberror", e => errors.push(e.error().message));
  context.on("response", response => {
    const path = new URL(response.url()).pathname;
    const expected = (path === "/api/dev/nfc" && [422, 503].includes(response.status()))
      || (path === "/api/status" && response.status() === 503);
    if (response.status() >= 400 && !expected) {
      errors.push(response.url() + " " + response.status());
    }
  });
  page = await context.newPage();
  await go("/");
  assert.equal(page.url(), base + "/now-playing");
  assert.equal((await (await page.request.get(base + "/healthz")).json()).status, "ok");
  await el('.callout a[href="/library"]').click();
  assert(await el(".empty-state").isVisible());
  pass("Local health, home redirect and empty shelf lead to the library");
  await button("Choose audio files").click();
  await button("Import to box").click();
  assert(await el("dialog [name=title]:invalid").isVisible());
  await button("Cancel").click();
  await button("Import audio").click();
  await page.keyboard.press("Escape");
  assert(!(await el("#import-dialog").isVisible()));
  pass("Required inputs, Cancel and Escape");
  for (const [audio, art] of [[invalid, null], [long, invalid]]) {
    await upload("Rejected", audio, art);
    await el("main .callout--error").waitFor();
    assert.equal(await el(".library-card").count(), 0);
  }
  pass("Unsupported audio and image uploads show errors without creating stories");
  const moon = "Pip and the Moon", train = "The Sleepy Train";
  await upload(moon, long, cover);
  const moonPath = new URL(page.url()).pathname;
  assert.deepEqual(await el(".track-list strong").allTextContents(), ["01 Opening", "02 Ending"]);
  const a = await createCard();
  await go(moonPath);
  assert.equal(await button("Create virtual card").count(), 0);
  pass("M4A and M4B import with cover, card creation and duplicate prevention");
  await nav("/library");
  await upload(train, long);
  const b = await createCard();
  await nav("/now-playing");
  assert.equal(await el("[data-card]").count(), 2);
  await until(() => card(a).locator("img").evaluate(img => img.naturalWidth > 0), "artwork");
  assert.equal(await card(b).locator(".story-picture").innerText(), "T");
  assert(await button("Remove card").isDisabled());
  pass("Assigned cards, artwork, no-cover fallback and idle removal");

  atStart(await select(a, "Enter"), moon);
  await until(async () => (await status()).playback.position_seconds >= 1.4, "advancing audio");
  await until(async () => parseFloat(await el("[data-progress-bar]").evaluate(e => e.style.width)) > 0, "progress");
  assert.match(await el("[data-bind=duration_label]").innerText(), /^0:2[78]$/);
  assert(await el("[data-artwork-wrap] img").isVisible());
  pass("Keyboard start, advancing time, duration, artwork and progress");
  const paused = await select(a, "Space");
  assert(paused.paused);
  await delay(400);
  assert(Math.abs((await status()).playback.position_seconds - paused.position_seconds) < 0.15);
  await page.reload();
  await until(async () => (await card(a).innerText()).includes("Resume"), "resume label");
  const resumed = await select(a);
  assert(resumed.playing && resumed.position_seconds >= paused.position_seconds - 0.1);
  pass("Keyboard pause, stable paused position, reload and tap to resume");
  await control("previous");
  await until(async () => (await status()).playback.position_seconds < 1, "restart of first chapter");
  await control("next");
  await until(async () => (await status()).playback.track_number === 2, "second chapter");
  await control("next");
  assert.equal((await status()).playback.track_number, 2);
  await control("previous");
  await until(async () => (await status()).playback.track_number === 1, "previous chapter");
  pass("First, next, last and previous chapter boundaries");
  await control("next");
  await until(async () => (await status()).playback.position_seconds > 1.8, "chapter two progress");
  const saved = await remove();
  assert.equal(saved.track_number, 2);
  const back = await select(a);
  assert.equal(back.track_number, 2);
  assert(Math.abs(back.position_seconds - saved.position_seconds) < 1);
  pass("Remove pauses, replacing the same card keeps chapter and position");
  atStart(await select(b), train);
  assert.equal(await el("[data-artwork-wrap]").innerText(), "T");
  await control("next");
  await until(async () => (await status()).playback.track_number === 2, "second story chapter two");
  atStart(await select(a), moon);
  assert.match(await el("[data-chapter]").innerText(), /Chapter 1 of 2/);
  pass("A to B to A always returns to the start, including both chapter and time");
  await control("toggle");
  assert((await status()).playback.paused);
  atStart(await select(b), train);
  await remove();
  atStart(await select(a), moon);
  pass("Switch after pause and after explicit removal restarts the selected story");
  await control("next");
  await until(async () => (await status()).playback.position_seconds > 2, "saved position");
  const last = await remove();
  await go("/library");
  await stop();
  await start();
  await go("/now-playing");
  const first = await select(a);
  assert.equal(first.track_number, 2);
  assert(Math.abs(first.position_seconds - last.position_seconds) < 1);
  pass("Restarting the player preserves the most recent card's bookmark");
  await remove();
  await stop();
  await start();
  await go("/now-playing");
  atStart(await select(b), train);
  pass("Choosing a different card after a restart ignores its previous position");
  await remove();
  for (const [key, wanted] of [["Home", 0], ["End", 100], ["ArrowLeft", 99]]) {
    await el("[data-volume]").press(key);
    await until(async () => (await status()).playback.volume === wanted, "volume " + wanted);
  }
  for (let i = 0; i < 5; i++) await el("[data-volume]").press("ArrowLeft");
  await until(async () => (await status()).playback.volume === 94, "last slider input");
  assert.equal(await el("[data-bind=volume]").innerText(), "94");
  pass("Volume minimum, maximum, keyboard and rapid changes");
  await page.route("**/api/volume", route => route.abort(), {times: 1});
  await el("[data-volume]").press("Home");
  await el("[data-control-error]").waitFor();
  await until(async () => await el("[data-volume]").inputValue() === "94", "restored volume");
  await el("[data-volume]").press("ArrowRight");
  await until(async () => (await status()).playback.volume === 95, "volume retry");
  await el("[data-control-error]").waitFor({state: "hidden"});
  pass("Failed volume adjustment restores the real value, then retries");


  await nav("/device");
  assert.equal(await el(".device-health").innerText(), "Ready");
  const testUid = "04ACDC99";
  const placeTag = async value => {
    await el("[data-dev-nfc] input").fill(value);
    const response = page.waitForResponse(base + "/api/dev/nfc");
    await button("Place tag").click();
    return (await response).status();
  };
  assert.equal(await placeTag("invalid-tag"), 422);
  await el("[data-tag-error]").waitFor();
  assert.equal((await status()).nfc.uid, null);
  pass("Malformed UID shows an inline error and leaves the reader alone");
  assert.equal(await placeTag("04:ac:dc:99"), 200);
  await until(async () => (await status()).nfc.last_unknown_uid === testUid, "unknown UID");
  await nav("/tags");
  assert.equal(await el("[data-unknown-input]").inputValue(), testUid);
  await el(".assign-form select").selectOption({label: train});
  await el('.assign-form [name="name"]').fill("Blue tag");
  await button("Assign tag").click();
  await until(() => playing(testUid), "new assignment to play immediately");
  atStart((await status()).playback, train);
  pass("Device, UID normalization, unknown card assignment and immediate playback");
  await nav("/now-playing");
  await until(async () => (await status()).playback.position_seconds > 1.8, "alias progress");
  atStart(await select(b), train);
  atStart(await select(testUid), train);
  pass("Switching between two different cards assigned to the same book restarts");
  await nav("/tags");
  const unassign = el(".tag-row").filter({hasText: testUid}).getByRole("button");
  page.once("dialog", dialog => dialog.dismiss());
  await unassign.click();
  assert(await playing(testUid));
  page.once("dialog", dialog => dialog.accept());
  await unassign.click();
  await page.waitForURL("**/tags?notice=unassigned");
  await until(async () => (await status()).playback.paused, "unassignment pause");
  await nav("/device");
  await button("Remove tag").click();
  await until(async () => (await status()).nfc.uid === null, "removal from device page");
  pass("Cancel, confirm and pause on unassignment, then remove simulated tag");
  await nav("/now-playing");
  await page.route("**/api/dev/nfc", route => route.fulfill({status: 503}), {times: 1});
  await card(a).click();
  await el("[data-card-error]").waitFor();
  assert.equal((await status()).nfc.uid, null);
  atStart(await select(a), moon);
  pass("Card request failure surfaces an error and retry succeeds");
  await page.route("**/api/controls/toggle", route => route.abort(), {times: 1});
  await el("[data-action=toggle]").click();
  await el("[data-control-error]").waitFor();
  assert(await playing(a));
  await control("toggle");
  await el("[data-control-error]").waitFor({state: "hidden"});
  assert((await status()).playback.paused);
  await control("toggle");
  pass("Failed transport control shows feedback and can be retried");
  const stale = await status();
  await page.route("**/api/status", route => route.fulfill({json: stale}));
  const second = await page.context().newPage();
  try {
    await second.goto(base + "/now-playing");
    await second.locator('[data-card="' + b + '"]').click();
    await second.locator('[data-shelf][aria-busy="false"]').waitFor();
    assert(await playing(b));
    assert.equal(await card(a).getAttribute("aria-pressed"), "true");
    await page.unroute("**/api/status");
    atStart(await select(a), moon);
    await second.locator('[data-card="' + a + '"][aria-pressed=true]').waitFor({timeout: 5000});
  } finally { await second.close(); }
  pass("Selecting a card in a stale tab cannot pause a different story");
  await card(b).click();
  await card(a).click();
  await el('[data-shelf][aria-busy="false"]').waitFor();
  await delay(500);
  assert(await playing(a));
  assert.equal(await card(a).getAttribute("aria-pressed"), "true");
  pass("Rapid card changes honor the last tap after the reader settles");
  await page.route("**/api/status", route => route.fulfill({status: 503}), {times: 2});
  atStart(await select(b), train);
  atStart(await select(a), moon);
  pass("Brief status failures while switching cards recover without replaying the command");
  await page.context().setOffline(true);
  try {
    await until(async () => (await el("[data-reader]").innerText()).includes("Waiting"), "connection message");
  } finally { await page.context().setOffline(false); }
  await until(async () => (await el("[data-reader]").innerText()) === moon, "connection restored");
  assert(await playing(a));
  await remove();
  pass("Status recovers after an offline interval without interrupting playback");
  await nav("/library");
  await upload("Short test", short.slice().reverse());
  assert.deepEqual(await el(".track-list strong").allTextContents(), ["2 Start", "10 End"]);
  pass("Multi-file import uses numeric filename order even when selected in reverse");
  const shortPath = new URL(page.url()).pathname;
  const c = await createCard();
  await nav("/now-playing");
  atStart(await select(c), "Short test");
  await until(async () => (await status()).playback.track_number === 2, "automatic advance", 8000);
  await until(async () => (await status()).playback.completed, "natural end", 8000);
  await until(async () => (await card(c).innerText()).includes("Replay"), "replay label");
  await delay(2200);
  const ended = (await status()).playback;
  assert(ended.completed && ended.paused && !ended.playing && ended.track_number === 2);
  pass("A finished story stays quiet through another status poll with the card in place");
  atStart(await select(c), "Short test");
  pass("Automatic chapter advance, natural completion and replay with MP3 and M4B");
  await control("toggle");
  await go(shortPath);
  const edit = el('form[action$="/edit"]');
  await edit.locator('[name="title"]').fill("Test & <story>");
  await edit.locator('[name="artwork"]').setInputFiles(cover);
  await button("Save changes").click();
  await page.waitForURL("**?notice=updated");
  assert.equal(await el("h1").innerText(), "Test & <story>");
  assert.equal(await el("[data-player-dock] [data-bind=title]").innerText(), "Test & <story>");
  await nav("/library");
  assert(await el(".library-card").filter({hasText: "Test & <story>"}).locator("img").isVisible());
  pass("Rename with special characters and replace cover");
  await go(shortPath);
  page.once("dialog", dialog => dialog.dismiss());
  await button("Delete content").click();
  assert.equal((await status()).playback.content_id, shortPath.split("/").at(-1));
  page.once("dialog", dialog => dialog.accept());
  await button("Delete content").click();
  await page.waitForURL("**/library?notice=deleted");
  assert.equal((await status()).playback.content_id, null);
  await until(async () => (await status()).nfc.uid === null, "deleted virtual card removal");
  await nav("/now-playing");
  assert.equal(await el("[data-card]").count(), 2);
  assert.equal(await card(c).count(), 0);
  pass("Cancel and confirm deletion of the loaded book, unload queue and remove its card");

  const layoutFailures = [];
  for (const route of ["/now-playing", "/library", moonPath, "/tags", "/device"]) {
    await go(route);
    for (const width of [320, 390, 600, 768, 1024, 1366]) {
      await page.setViewportSize({width, height: 820});
      const overflow = await page.evaluate(async () => {
        await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
        const bad = [...document.querySelectorAll("button,input,select,nav a,[data-player-dock]")]
          .filter(e => e.getBoundingClientRect().right > innerWidth + 1);
        const mute = document.querySelector(".mute-control").getBoundingClientRect();
        const slider = document.querySelector("[data-volume]").getBoundingClientRect();
        if (slider.width < 75 || (mute.x < slider.right && slider.x < mute.right)) {
          bad.push(document.querySelector(".mute-control"));
        }
        return {extra: document.documentElement.scrollWidth - innerWidth, nodes: bad.map(e => e.name || e.textContent.trim().slice(0,18))};
      });
      if (overflow.extra > 1 || overflow.nodes.length) layoutFailures.push({route, width, overflow});
      for (const dialog of await el("[data-dialog-open]").all()) {
        await dialog.click();
        const tooWide = await el("dialog[open]").evaluate(d => d.scrollWidth > d.clientWidth + 1);
        if (tooWide) layoutFailures.push({route:await dialog.innerText(), width});
        await page.keyboard.press("Escape");
      }
    }
  }
  assert.deepEqual(layoutFailures, []);
  pass("Five pages and import, transfer and sleep dialogs fit 320, 390, 600, 768, 1024 and 1366 px");
  for (const [width,height] of [[320,568], [640,375], [768,820]]) {
    await page.setViewportSize({width,height});
    for (const name of ["maximum", "pin", "confirm"]) {
      const field = el(`[name=${name}]`);
      await field.evaluate(input => input.scrollIntoView({block:"center"}));
      const visible = await field.evaluate(input => {
        const r = input.getBoundingClientRect();
        return document.elementFromPoint(r.x + r.width/2, r.y + r.height/2) === input;
      });
      assert(visible, `Hidden ${name} input at ${width} × ${height}`);
    }
  }
  pass("Parent controls remain reachable on short phone, landscape and tablet screens");
  await page.setViewportSize({width: 390, height: 844});
  await nav("/library");
  await nav("/tags");
  await nav("/device");
  await nav("/now-playing");
  atStart(await select(a), moon);
  await control("next");
  await until(async () => (await status()).playback.track_number === 2, "mobile next");
  await remove();
  pass("Mobile navigation, card, chapter and removal controls");
  await nav("/device");
  const saveLimit = async (limit, pin, first = false) => {
    await el("[name=maximum]").fill(String(limit));
    await el("[name=pin]").fill(pin);
    if (first) await el("[name=confirm]").fill(pin);
    await button("Save limit").click();
    await el("main > .callout[role=status]").waitFor();
  };
  await saveLimit(38, "0082", true);
  assert.equal((await status()).playback.volume_limit, 38);
  assert.equal((await status()).playback.volume, 38);
  assert.equal(await el("[data-volume]").getAttribute("max"), "38");
  await saveLimit(91, "0000");
  assert.match(await el("main > .callout[role=status]").innerText(), /Incorrect parent PIN/);
  assert.equal((await status()).playback.volume_limit, 38);
  await saveLimit(32, "0082");
  await stop();
  await start();
  await go("/now-playing");
  assert.equal((await status()).playback.volume, 32);
  assert.equal(await el("[data-volume]").getAttribute("max"), "32");
  pass("Parent PIN and maximum volume apply immediately and survive restart");
  await select(a);
  await control("mute");
  assert.equal((await status()).playback.volume, 0);
  assert(await playing(a));
  assert(await button("Unmute").isVisible());
  await control("unmute");
  assert.equal((await status()).playback.volume, 32);
  await el("[data-volume]").evaluate(slider => {
    slider.value = "27";
    slider.dispatchEvent(new Event("input"));
    document.querySelector("[data-action=mute]").click();
  });
  await until(async () => (await status()).playback.volume === 0, "mute during slider input");
  await control("unmute");
  assert.equal((await status()).playback.volume, 27);
  await el("[data-volume]").press("End");
  await until(async () => (await status()).playback.volume === 32, "slider at ceiling");
  pass("Mobile mute restores the capped level without pausing");
  const timer = el(".sleep-control");
  await timer.click();
  await button("15 min").click();
  await el("[name=fade]").uncheck();
  await button("Start timer").click();
  await el("#sleep-dialog").waitFor({state:"hidden"});
  assert.equal((await status()).playback.fade_seconds, 0);
  await page.reload();
  await until(async () => /1[45]:/.test(await timer.innerText()), "reloaded timer");
  await timer.click();
  assert.equal(await el("[name=minutes]").inputValue(), "15");
  assert(!(await el("[name=fade]").isChecked()));
  await button("Cancel timer").click();
  await el("#sleep-dialog").waitFor({state:"hidden"});
  assert.equal((await status()).playback.sleep_remaining, 0);
  assert(await playing(a));
  await remove();
  pass("Mobile timer presets, fade option, reload and cancellation");

  await nav("/library");
  await upload("Bedtime", [silentTrack("Night.mp3", 100)]);
  const night = await createCard();
  await nav("/now-playing");
  atStart(await select(night), "Bedtime");
  await timer.click();
  await el("[name=minutes]").fill("1");
  await el("[name=fade]").check();
  await button("Start timer").click();
  await el("#sleep-dialog").waitFor({state:"hidden"});
  assert.equal((await status()).playback.fade_seconds, 60);
  await page.close();
  // Observe mpv directly so HTTP status polling cannot accidentally drive the timer.
  const playerState = () => JSON.parse(execFileSync("python", ["-c", `
import json, sys
from familybox.playback.mpv import MpvClient
with MpvClient(manage_process=False, socket_path=sys.argv[1]) as client:
    print(json.dumps([client.get_property(k) for k in ("volume", "pause", "time-pos")]))
`, path.join(root, "cache/mpv.sock")], {cwd:root, env, encoding:"utf8"}));
  const startTime = Date.now();
  let previousLevel = 33;
  for (const elapsed of [5, 30, 54]) {
    await delay(Math.max(0, elapsed*1000 - (Date.now()-startTime)));
    const [level, paused] = playerState();
    assert(!paused && level > 0 && level < previousLevel);
    assert(Math.abs(level - (60-elapsed)*32/60) < 3);
    console.log("Fade at", elapsed, "seconds:", level);
    previousLevel = level;
  }
  await delay(Math.max(0, 62000 - (Date.now()-startTime)));
  const [level, timerPaused, position] = playerState();
  assert(timerPaused && level === 32 && position >= 59 && position < 64);
  pass("One-minute fade and pause in real mpv while the browser tab is closed");
  page = await context.newPage();
  await go("/now-playing");
  const asleep = (await status()).playback;
  assert(asleep.paused && !asleep.completed && asleep.sleep_remaining === 0);
  const wake = await select(night);
  assert(wake.playing && Math.abs(wake.position_seconds - position) < 1);
  await remove();
  pass("Timer expiry saves the story position and manual resume stays within the limit");
  const download = async (label, filename) => {
    const pending = page.waitForEvent("download");
    await page.getByRole("link", {name:label}).click();
    const file = await pending;
    assert.equal(file.suggestedFilename(), filename);
    const destination = path.join(root, filename);
    await file.saveAs(destination);
    assert(fs.statSync(destination).size > 1000);
    return destination;
  };
  const transfer = async (file, includeCards = false) => {
    await button("Back up & transfer").click();
    await el("[name=backup]").setInputFiles(file);
    assert(!(await el("[name=include_cards]").isChecked()));
    if (includeCards) await el("[name=include_cards]").check();
    await button("Import backup").click();
    await el("#transfer-dialog").waitFor({state:"hidden"});
    return el("main > .callout[role=status]").innerText();
  };
  await go(moonPath);
  const storyZip = await download("Download story ZIP", "FamilyBox-story.zip");
  await nav("/library");
  await button("Back up & transfer").click();
  const libraryZip = await download("Download library ZIP", "FamilyBox-library.zip");
  await page.keyboard.press("Escape");
  assert(fs.statSync(libraryZip).size > fs.statSync(storyZip).size);
  pass("Download an individual story and the complete library");
  await page.close();
  await stop();
  // A second independent player uses the standard Pi UI with simulated hardware.
  env.FAMILYBOX_ROOT = path.join(root, "destination");
  env.FAMILYBOX_DEVICE_ID = "destination";
  env.FAMILYBOX_DEV_ENDPOINTS = "false";
  await start();
  page = await context.newPage();
  await page.setViewportSize({width:390, height:844});
  await go("/library");
  assert.equal(await el(".library-card").count(), 0);
  assert.match(await transfer(invalid), /intact FamilyBox ZIP/);
  assert.equal(await el(".library-card").count(), 0);
  assert.match(await transfer(storyZip), /Added 1 story and 0 card assignments/);
  assert.equal(await el(".library-card").count(), 1);
  assert(await el(".library-card img").evaluate(img => img.complete && img.naturalWidth > 0));
  await el(".library-card").click();
  assert.deepEqual(await el(".track-list strong").allTextContents(), ["01 Opening", "02 Ending"]);
  assert.equal(await button("Create virtual card").count(), 0);
  assert.equal((await status()).playback.volume_limit, 100);
  await nav("/library");
  assert.match(await transfer(libraryZip), /Added 2 stories and 0 card assignments. Skipped 1 existing story/);
  assert.equal(await el(".library-card").count(), 3);
  await nav("/tags");
  assert.equal(await el(".tag-row").count(), 0);
  pass("Transfer to an independent player with cover, chapters and separate card and volume settings");
  await nav("/library");
  assert.match(await transfer(libraryZip, true), /Added 0 stories and 3 card assignments/);
  assert.match(await transfer(libraryZip, true), /Added 0 stories and 0 card assignments/);
  await nav("/tags");
  assert.equal(await el(".tag-table form").count(), 3);
  assert.equal((await status()).playback.content_id, null);
  pass("Repeated imports skip existing items, support optional card restore and never autoplay");
  await page.close();
  await stop();
  env.FAMILYBOX_DEV_ENDPOINTS = "true";
  await start();
  page = await context.newPage();
  await go("/now-playing");
  atStart(await select(a), moon);
  await control("next");
  await until(async () => (await status()).playback.track_number === 2, "imported chapter two");
  await remove();
  pass("Restored cards and chapter playback work after a restart");
  assert.deepEqual(errors, []);
  pass("No uncaught JavaScript errors, server exceptions or unexpected HTTP errors");
}

suite().catch(error => { console.error(error); process.exitCode = 1; }).finally(async () => {
  try {
    await browser?.close();
  } finally {
    await stop();
    fs.rmSync(root, { recursive: true, force: true });
  }
});
