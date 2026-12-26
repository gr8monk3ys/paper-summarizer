"""Use the app in a real browser, at desktop and phone width.

Needs Google Chrome. Skipped when there is none, except in CI. Pictures of each page
go to $SCREENSHOT_DIR when it is set. Set BROWSER_MODEL=t5-small to use the real T5
instead of the DeepSeek stub.
"""

import os
from pathlib import Path

import pytest
from playwright.sync_api import Error, expect, sync_playwright

from paper_summarizer.web.pdf import build_pdf
from tests.test_responsive import running_app

PAPER = Path(__file__).with_name("sample_paper.md")
MODEL = os.getenv("BROWSER_MODEL", "deepseek")
SCREENSHOTS = os.getenv("SCREENSHOT_DIR")
SUMMARY_TIMEOUT_MS = 180_000

# Finds what a person would call broken: text or controls off the screen, controls on
# top of each other or sticking out of their panel, wrapped button labels, centered
# text in a box that is not centered, and text too faint to read (WCAG AA contrast).
LAYOUT_PROBLEMS = """() => {
    const problems = [];
    const shown = element => element.checkVisibility({visibilityProperty: true})
        && !element.closest('.sr-only, option, canvas')
        && element.getBoundingClientRect().width > 1;
    const name = element => element.tagName.toLowerCase() + ' "'
        + (element.id || element.textContent.trim().slice(0, 40)) + '"';

    const rgba = color => {
        const [r, g, b, a = 1] = color.match(/[\\d.]+/g).map(Number);
        return [r, g, b, a];
    };
    const over = (top, below) =>
        [0, 1, 2].map(i => top[i] * top[3] + below[i] * (1 - top[3]));
    const background = element => {
        if (!element) return [15, 18, 23];
        const color = rgba(getComputedStyle(element).backgroundColor);
        return color[3] === 1
            ? color.slice(0, 3)
            : over(color, background(element.parentElement));
    };
    const luminance = color => {
        const [r, g, b] = color.map(value => {
            value /= 255;
            return value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };

    for (const element of document.body.querySelectorAll('*')) {
        const hasText = Array.from(element.childNodes).some(
            node => node.nodeType === Node.TEXT_NODE && node.textContent.trim());
        if (!hasText || !shown(element)) continue;
        const box = element.getBoundingClientRect();
        if (box.left < -1 || box.right > innerWidth + 1) {
            problems.push(name(element) + ' runs off the screen');
        }
        const style = getComputedStyle(element);
        if (element.tagName === 'P' && style.textAlign === 'center') {
            const parent = element.parentElement.getBoundingClientRect();
            if (Math.abs(box.left - parent.left - (parent.right - box.right)) > 2) {
                problems.push(name(element) + ' is not centered');
            }
        }
        const below = background(element);
        const [light, dark] = [luminance(over(rgba(style.color), below)), luminance(below)]
            .sort((a, b) => b - a);
        const ratio = (light + 0.05) / (dark + 0.05);
        const size = parseFloat(style.fontSize);
        const large = size >= 24 || (size >= 18.66 && style.fontWeight >= 700);
        if (ratio < (large ? 3 : 4.5) && !element.disabled) {
            problems.push(name(element) + ' has contrast ' + ratio.toFixed(1));
        }
    }

    const controls = Array.from(
        document.querySelectorAll('button, a, input, select, textarea')).filter(shown);
    for (const control of controls) {
        const panel = control.closest('.panel-shell');
        if (panel && control.getBoundingClientRect().right
            > panel.getBoundingClientRect().right) {
            problems.push(name(control) + ' sticks out of its panel');
        }
        if (control.matches('.submit-button, .quiet-button')) {
            const label = document.createRange();
            label.selectNodeContents(control);
            if (label.getClientRects().length > 1) {
                problems.push(name(control) + ' has a wrapped label');
            }
        }
    }
    controls.forEach((first, index) => controls.slice(index + 1).forEach(second => {
        if (first.contains(second) || second.contains(first)) return;
        const [a, b] = [first.getBoundingClientRect(), second.getBoundingClientRect()];
        const width = Math.min(a.right, b.right) - Math.max(a.left, b.left);
        const height = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (width > 2 && height > 2) {
            problems.push(name(first) + ' overlaps ' + name(second));
        }
    }));
    return problems;
}"""


@pytest.fixture(scope="module")
def browser():
    with sync_playwright() as playwright:
        try:
            chrome = playwright.chromium.launch(channel="chrome")
        except Error as error:
            if os.getenv("CI"):
                raise
            pytest.skip(f"no browser: {str(error).splitlines()[0]}")
        yield chrome
        chrome.close()


@pytest.mark.parametrize(
    "name, width, height", [("desktop", 1280, 800), ("phone", 390, 844)]
)
def test_every_page(browser, together, tmp_path, name, width, height):
    problems = []

    def check(page, label):
        page.wait_for_load_state("networkidle")
        if SCREENSHOTS:
            path = Path(SCREENSHOTS) / f"{name}-{label}.png"
            page.screenshot(path=path, full_page=True)
        overflow = page.evaluate(
            "document.documentElement.scrollWidth - document.documentElement.clientWidth"
        )
        if overflow > 0:
            problems.append(f"{label}: {overflow}px wider than the screen")
        if label != "docs":  # that page is Swagger UI's own
            found = page.evaluate(LAYOUT_PROBLEMS)
            problems.extend(f"{label}: {problem}" for problem in found)

    with running_app() as url:
        page = browser.new_context(
            viewport={"width": width, "height": height}, base_url=url
        ).new_page()
        page.on(
            "console",
            lambda message: (
                message.type == "error"
                # Reported below, with the address.
                and "Failed to load resource" not in message.text
                and problems.append(message.text)
            ),
        )
        page.on(
            "response",
            lambda response: (
                response.status >= 400
                and problems.append(f"{response.status} from {response.url}")
            ),
        )
        page.on("pageerror", lambda error: problems.append(str(error)))

        page.goto("/")
        page.wait_for_url("**/login")
        check(page, "login")
        page.fill("#auth-email", f"{name}@example.com")
        page.fill("#auth-password", "password1")
        page.click("#registerButton")
        page.wait_for_url(url + "/")
        check(page, "home")

        # Pasted text, evidence, export
        page.click(".tab-button[data-source=text]")
        page.fill("#text", PAPER.read_text())
        page.select_option("#model_type", MODEL)
        page.click("button[type=submit]")
        expect(page.locator("#result")).to_be_visible(timeout=SUMMARY_TIMEOUT_MS)
        page.click("#generateEvidenceButton")
        expect(page.locator("#evidence-list .summary-card").first).to_be_visible()
        check(page, "summary")
        with page.expect_download() as download:
            page.click("#result button[data-format=pdf]")
        assert download.value.path().read_bytes().startswith(b"%PDF")

        # A PDF upload
        pdf = tmp_path / "trees.pdf"
        pdf.write_bytes(build_pdf([("Trees", PAPER.read_text().splitlines())]))
        page.click(".tab-button[data-source=file]")
        page.set_input_files("#file", pdf)
        page.click("button[type=submit]")
        expect(page.locator("#result")).to_be_hidden()
        expect(page.locator("#result")).to_be_visible(timeout=SUMMARY_TIMEOUT_MS)

        # An address the server must not visit
        page.click(".tab-button[data-source=url]")
        page.fill("#url", "http://169.254.169.254/latest/meta-data/")
        page.click("button[type=submit]")
        expect(page.locator("#error-message")).to_contain_text("not allowed")
        problems.remove(f"400 from {url}/summarize")  # the one we asked for
        page.click(".tab-button[data-source=history]")
        expect(page.locator("#history-list .summary-card")).to_have_count(2)

        # A batch with one bad file
        bad = tmp_path / "bad.pdf"
        bad.write_bytes(b"not a pdf")
        page.goto("/batch")
        expect(page.locator("#model_type option")).to_have_count(2)
        page.set_input_files("#files", [pdf, PAPER, bad])
        page.select_option("#model_type", MODEL)
        page.click("button[type=submit]")
        expect(page.locator("#results-list .summary-card")).to_have_count(
            2, timeout=SUMMARY_TIMEOUT_MS
        )
        expect(page.locator("#error-message")).to_contain_text("bad.pdf: Invalid PDF")
        check(page, "batch")

        page.goto("/library")
        expect(page.locator("#summaryList .summary-card")).to_have_count(4)
        check(page, "library")
        page.fill("#search", "sample_paper")
        expect(page.locator("#summaryList .summary-card:visible")).to_have_count(1)

        page.goto("/synthesis")
        page.locator("#summary-picker input").nth(0).check()
        page.locator("#summary-picker input").nth(1).check()
        page.click("#runSynthesisButton")
        expect(page.locator("#synthesis-citations div")).to_have_count(2)
        check(page, "synthesis")

        # A saved default shows up on the home page
        page.goto("/settings")
        expect(page.locator("#defaultModel option")).to_have_count(2)
        page.wait_for_load_state("networkidle")
        page.on("dialog", lambda dialog: dialog.accept())
        page.select_option("#defaultModel", MODEL)
        page.fill("#summaryLength", "3")
        page.click("#saveSettingsButton")
        check(page, "settings")
        page.goto("/")
        expect(page.locator("#num_sentences")).to_have_value("3")
        expect(page.locator("#model_type")).to_have_value(MODEL)

        for path in ("analytics", "archive"):
            page.goto(f"/{path}")
            check(page, path)

        page.goto("/docs")
        expect(page.locator(".opblock").first).to_be_visible()
        check(page, "docs")

        if width < 768:
            page.goto("/")
            page.click("#mobileMenuButton")
            expect(page.locator("#mobileMenu")).to_be_visible()
            check(page, "menu")
        page.context.close()

    assert problems == []
