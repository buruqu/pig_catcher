"""以本地开发素材和离线 Chrome 验证单人、双人贺图与 320 像素预览。"""

from __future__ import annotations

import argparse
import asyncio
import json
from base64 import b64decode, b64encode
from datetime import date
from html import escape
from pathlib import Path

from playwright.async_api import Page, async_playwright

from pig_catcher.domain.birthday_copy import greeting
from pig_catcher.domain.birthdays import BIRTHDAYS
from pig_catcher.rendering.birthday import birthday_cake_path, render_birthday
from pig_catcher.rendering.renderer import PigCatcherRenderer
from tools.verify_release_render import OPTIONS, BrowserRenderer


async def _album(page: Page, output: Path) -> None:
    rows = []
    for key, member in BIRTHDAYS.items():
        data = b64encode(birthday_cake_path(key).read_bytes()).decode("ascii")
        rows.append(
            f'<figure><img src="data:image/png;base64,{data}"><b>{escape(member.character)}</b>'
            f'<span>{escape(member.food_name)}</span></figure>'
        )
    await page.set_content(
        '<!doctype html><meta charset="utf-8"><style>'
        'body{margin:0;background:#fffaf5;color:#6e3848;font:14px "Microsoft YaHei",sans-serif}'
        'main{display:grid;grid-template-columns:repeat(10,168px);width:max-content;padding:12px}'
        'figure{display:grid;justify-items:center;gap:2px;margin:0;padding-bottom:15px}'
        'img{width:145px;height:145px}b{font-size:16px}span{color:#95675b}</style>'
        '<main>' + "".join(rows) + '</main>'
    )
    await page.evaluate("Promise.all(Array.from(document.images,i=>i.decode()))")
    await page.locator("main").screenshot(path=output / "生日蛋糕总览.png")


async def preview(library: Path, output: Path) -> None:
    entries = json.loads((library / "assets.json").read_text(encoding="utf-8"))["entries"]
    paths = {e["template_id"]: library / e["image"] for e in entries if e["kind"] == "pig" and e["scope"] == "common"}
    output.mkdir(parents=True, exist_ok=True)
    facts = {}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(channel="chrome", headless=True)
        try:
            page = await browser.new_page(viewport={"width": 1200, "height": 1600}, offline=True)
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: errors.append(r.url) if r.url.startswith(("http:", "https:")) else None)
            cap = BrowserRenderer(page)
            renderer = PigCatcherRenderer(cap, OPTIONS)
            for name, ids in (("丸山彩", ("aya",)), ("冰川姐妹", ("hina", "sayo")), ("汐见萤", ("hotaru",))):
                people = tuple(BIRTHDAYS[k] for k in ids)
                message = greeting(date(2026, people[0].month, people[0].day), people)
                artwork = {b.identity: paths[b.template_id] for b in people}
                card = await render_birthday(renderer, birthdays=people, pig_paths=artwork, message=message)
                (output / f"{name}.png").write_bytes(b64decode(card.image_base64, validate=True))
                root = page.locator("[data-pig-catcher-root]")
                assert not (errors or cap.facts["broken"] or cap.facts["overflow"]), (errors, cap.facts)
                assert cap.facts["escaped"]
                assert cap.facts["images"] == len(ids) * 2 and not cap.facts["missing"]
                copy = await root.inner_text()
                assert all(p in copy for p in message.splitlines())
                assert all(term in copy for term in ("无需转发", "直接到账", "/吃菜 生日蛋糕", "10 次", "2%"))
                assert copy.count("×1") == len(ids) * 2
                if "hotaru" in ids:
                    assert "随机乐队 SP" in copy
                facts[name] = dict(cap.facts, bytes=card.byte_length, external_requests_and_errors=list(errors))
                await root.evaluate("e=>{e.style.zoom=320/e.offsetWidth}")
                await root.screenshot(path=output / f"{name}-320.png")
            await _album(page, output)
            assert not errors, errors
        finally:
            await browser.close()
    print(json.dumps(facts, ensure_ascii=False))
    (output / "验收.json").write_text(json.dumps(facts, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    asyncio.run(preview(args.library, args.out))
