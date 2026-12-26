"""Lets agents see: opens pages in a real browser, uses them, and returns pictures.

Uses the Edge or Chrome already on the computer, with a clean profile, so no browser
download is needed and nothing you are signed in to is visible.
"""

from __future__ import annotations

import asyncio
import base64
import os

CHANNELS = ("msedge", "chrome", "chromium")
MAX_SIDE = 1600  # bigger pictures cost more, and the API rejects very large ones
STEP_MS = 10_000
LOOK_SECONDS = 45
STEPS = "click, fill, press, hover, scroll, wait"


def picture(data: bytes) -> dict:
    source = {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(data).decode()}
    return {"type": "image", "source": source}


class Eyes:
    """One browser shared by the whole team. Each look gets its own clean session."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.driver = None
        self.browser = None

    async def _open(self):
        async with self.lock:
            if self.browser and self.browser.is_connected():
                return self.browser
            try:
                from playwright.async_api import Error, async_playwright
            except ImportError:
                raise ValueError("looking at pages needs an update: the person must run setup.ps1 again") from None
            self.driver = self.driver or await async_playwright().start()
            custom = os.environ.get("HIVE_BROWSER")
            for options in [{"executable_path": custom}] if custom else [{"channel": c} for c in CHANNELS]:
                try:
                    self.browser = await self.driver.chromium.launch(**options)
                    return self.browser
                except Error as error:
                    problem = str(error).splitlines()[0]
            raise ValueError(f"no usable Edge or Chrome on this computer ({problem})")

    async def close(self) -> None:
        if self.driver:
            await self.driver.stop()  # closes the browser too
        self.driver = self.browser = None

    async def look(self, url: str, width: int, height: int, dark: bool, full: bool, steps: list[str]) -> tuple[str, bytes]:
        """Open a page, do the steps, and return (what was noticed, JPEG)."""
        await self._open()
        # A page stuck in a loop never answers, and Playwright waits for it forever.
        allowed = LOOK_SECONDS + len(steps) * STEP_MS / 1000
        try:
            return await asyncio.wait_for(self._look(url, width, height, dark, full, steps), allowed)
        except asyncio.TimeoutError:
            raise ValueError(f"the page froze: it did not answer within {allowed:.0f} seconds. "
                             "Look for a script that loops without end.") from None

    async def _shut(self, session) -> None:
        try:
            await asyncio.wait_for(session.close(), 10)
        except asyncio.TimeoutError:  # the browser itself is stuck, so the next look gets a new one
            browser, self.browser = self.browser, None
            asyncio.ensure_future(browser.close())

    async def _look(self, url: str, width: int, height: int, dark: bool, full: bool, steps: list[str]) -> tuple[str, bytes]:
        from_step = ""
        browser = await self._open()
        from playwright.async_api import Error

        width, height = max(200, min(width, MAX_SIDE)), max(200, min(height, MAX_SIDE))
        session = await browser.new_context(
            viewport={"width": width, "height": height},
            color_scheme="dark" if dark else "light",
            has_touch=width < 600,
            accept_downloads=False,
        )
        problems: list[str] = []
        try:
            page = await session.new_page()
            page.set_default_timeout(STEP_MS)
            page.on("console", lambda m: m.type == "error" and problems.append(f"console error: {m.text}"))
            page.on("pageerror", lambda e: problems.append(f"script error: {e.message}"))
            page.on("requestfailed", lambda r: problems.append(f"failed to load: {r.url[:200]}"))
            page.on("dialog", lambda d: asyncio.ensure_future(self._dismiss(d, problems)))
            await page.goto(url, wait_until="load", timeout=30_000)
            for step in steps:
                from_step = f"step '{step}': "
                await self._step(page, step)
            from_step = ""
            await page.wait_for_timeout(500)  # let animations settle
            seen = await page.evaluate(
                "() => ({title: document.title, w: document.documentElement.scrollWidth, h: document.documentElement.scrollHeight})"
            )
            tall = min(max(seen["h"], height), MAX_SIDE)
            if full:
                await page.set_viewport_size({"width": width, "height": tall})
                await page.wait_for_timeout(200)
            data = await page.screenshot(type="jpeg", quality=80)
        except Error as error:
            noticed = "".join(f"\n{p}" for p in problems[:20])
            raise ValueError(f"{from_step}{error}{noticed}") from None
        finally:
            await self._shut(session)

        notes = [f"{page.url}\ntitle: {seen['title'] or '(none)'}\npage height: {seen['h']}px"]
        if seen["w"] > width:
            notes.append(f"it scrolls sideways: the page is {seen['w']}px wide in a {width}px window")
        if full and seen["h"] > MAX_SIDE:
            notes.append(f"cut off at {MAX_SIDE}px; use a scroll step to see further down")
        return "\n".join(notes + (problems[:20] or ["no errors in the browser"])), data

    @staticmethod
    async def _dismiss(dialog, problems: list[str]) -> None:
        problems.append(f"a {dialog.type} box appeared and was accepted: {dialog.message}")
        await dialog.accept()

    @staticmethod
    async def _step(page, step: str) -> None:
        action, _, rest = step.strip().partition(" ")
        rest = rest.strip()
        if action == "click":
            await page.locator(rest).first.click()
        elif action == "hover":
            await page.locator(rest).first.hover()
        elif action == "press":
            await page.keyboard.press(rest)
        elif action == "fill" and " => " in rest:
            where, _, text = rest.partition(" => ")
            await page.locator(where).first.fill(text)
        elif action == "scroll" and rest.isdigit():
            await page.evaluate("y => scrollTo(0, y)", int(rest))
        elif action == "scroll":
            await page.locator(rest).first.scroll_into_view_if_needed()
        elif action == "wait" and rest.isdigit():
            await page.wait_for_timeout(min(int(rest), STEP_MS))
        else:
            raise ValueError(f"cannot understand step '{step}'. Steps start with one of: {STEPS}")

    async def image(self, data: bytes) -> bytes:
        """Redraw any image the browser can read as a JPEG the API is sure to accept."""
        browser = await self._open()
        session = await browser.new_context(viewport={"width": MAX_SIDE, "height": MAX_SIDE})
        try:
            page = await session.new_page()
            result = await page.evaluate(
                """async ([data, max]) => {
                  const image = new Image();
                  image.src = "data:" + (atob(data.slice(0, 400)).includes("<") ? "image/svg+xml" : "image/png") + ";base64," + data;
                  try { await image.decode(); } catch { return null; }
                  const w = image.naturalWidth || 800, h = image.naturalHeight || 800, k = Math.min(1, max / Math.max(w, h));
                  const canvas = document.createElement("canvas");
                  canvas.width = Math.max(1, w * k); canvas.height = Math.max(1, h * k);
                  const pen = canvas.getContext("2d");
                  pen.fillStyle = "#fff"; pen.fillRect(0, 0, canvas.width, canvas.height);
                  pen.drawImage(image, 0, 0, canvas.width, canvas.height);
                  return canvas.toDataURL("image/jpeg", 0.85).split(",")[1];
                }""",
                [base64.b64encode(data).decode(), MAX_SIDE],
            )
        finally:
            await self._shut(session)
        if not result:
            raise ValueError("this is not an image the browser can open, or it is damaged")
        return base64.b64decode(result)
