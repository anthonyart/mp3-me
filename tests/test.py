"""End-to-end checks for both players. Run: python tests/test.py
Needs: pip install playwright && playwright install chromium"""
import functools, http.server, re, shutil, sys, tempfile, threading
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent / 'out'
OUT.mkdir(exist_ok=True)
failed = []


def check(name, ok):
    print('PASS' if ok else 'FAIL', name)
    if not ok:
        failed.append(name)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def serve():
    s = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Quiet, directory=str(ROOT)))
    threading.Thread(target=s.serve_forever, daemon=True).start()
    return s


def helpers(page, label):
    page.on('pageerror', lambda e: check(f'{label}: no script errors ({e})', False))
    now = lambda: page.inner_text('#now')
    playing = lambda: page.evaluate("!document.getElementById('audio').paused")

    def finish():  # jump to the end of the song and let autoplay do its job
        page.evaluate("(a => a.currentTime = a.duration - 0.4)(document.getElementById('audio'))")
        page.wait_for_timeout(1500)
    return now, playing, finish


def phone(browser, p, device, bad):
    server = serve()
    ctx = browser.new_context(**p.devices[device])
    page = ctx.new_page()
    now, playing, finish = helpers(page, device)
    rows, boxes = page.locator('li'), page.locator('li input')
    page.goto(f'http://localhost:{server.server_port}/')
    page.evaluate('navigator.serviceWorker.ready.then(() => 1)')
    page.tap('#samples')
    page.wait_for_timeout(1200)
    check(f'{device}: sample songs load', rows.count() == 3)
    page.set_input_files('#picker', [str(bad)])
    page.wait_for_timeout(500)
    check(f'{device}: adds a picked file', rows.count() == 4)
    page.set_input_files('#picker', [str(bad)])
    page.wait_for_timeout(500)
    check(f'{device}: ignores a file it already has', rows.count() == 4)
    rows.nth(0).locator('button').tap()
    page.wait_for_timeout(500)
    check(f'{device}: tap plays', playing() and now() == '01 Morning Coffee')
    boxes.nth(1).uncheck()
    finish()
    check(f'{device}: autoplay skips unchecked', playing() and now() == '03 Low Tide')
    finish()
    check(f'{device}: skips a damaged file and loops', playing() and now() == '01 Morning Coffee')
    server.shutdown()
    server.server_close()
    ctx.set_offline(True)
    page.reload()
    page.wait_for_timeout(800)
    check(f'{device}: opens offline and remembers unchecks', rows.count() == 4 and not boxes.nth(1).is_checked())
    rows.nth(2).locator('button').tap()
    page.wait_for_timeout(1500)
    check(f'{device}: plays offline', playing() and now() == '03 Low Tide')
    check(f'{device}: no sideways scroll', page.evaluate('document.documentElement.scrollWidth <= innerWidth'))
    page.screenshot(path=OUT / f'{device}.png'.replace(' ', '-'))
    page.tap('#remove')
    page.tap('#remove')
    page.wait_for_timeout(500)
    check(f'{device}: deletes unchecked songs', rows.count() == 3)
    ctx.close()


# Stand-in for the folder window, which a script cannot click
FAKE_PICKER = """
const file = n => ({ kind: 'file', getFile: async () => new File(['x'], n) });
const dir = o => ({ kind: 'directory', name: 'Music', requestPermission: async () => 'granted',
  entries: async function* () { for (const k in o) yield [k, o[k]]; } });
window.music = { 'a.mp3': file('a.mp3'), 'notes.txt': file('notes.txt'), 'deep': dir({ 'er': dir({ 'b.MP3': file('b.MP3') }) }) };
window.showDirectoryPicker = async () => { window.picks = (window.picks || 0) + 1; return dir(window.music); };
"""


def computer(browser, music):
    url = (ROOT / 'mp3-me.html').as_uri()
    page = browser.new_page(viewport={'width': 800, 'height': 560}, device_scale_factor=2)
    now, playing, finish = helpers(page, 'Computer')
    page.goto(url)
    page.set_input_files('#picker', str(music))
    page.wait_for_timeout(800)
    check('Computer: reads subfolders', page.locator('li').count() == 4)
    check('Computer: starts by itself', playing() and now() == '01 Morning Coffee')
    page.locator('li input').nth(1).uncheck()
    finish()
    check('Computer: autoplay skips unchecked and damaged', playing() and now() == '03 Low Tide')
    page.screenshot(path=OUT / 'Computer.png')
    page.reload()
    page.set_input_files('#picker', str(music))
    page.wait_for_timeout(500)
    check('Computer: remembers unchecks', not page.locator('li input').nth(1).is_checked())

    page = browser.new_page()
    page.add_init_script(FAKE_PICKER)
    page.goto(url)
    page.click('#refresh')
    page.wait_for_timeout(500)
    check('Computer: folder scan finds nested MP3s only', page.locator('li').count() == 2)
    page.evaluate("music['c.mp3'] = music['a.mp3']")
    page.click('#refresh')
    page.wait_for_timeout(500)
    check('Computer: refresh finds new songs without asking again',
          page.locator('li').count() == 3 and page.evaluate('picks') == 1)


def versions():
    find = lambda f, rx: re.findall(rx, (ROOT / f).read_text(encoding='utf-8'))
    seen = (find('index.html', r"const VERSION = '([^']+)'") + find('sw.js', r"'mp3-me-([\d.]+)'")
            + find('mp3-me.html', r'mp3-me (\d[\d.]*) ·') + find('mp3-me.html', r'version=([\d.]+)'))
    check(f'Version matches everywhere {seen}', len(seen) == 4 and len(set(seen)) == 1)


with tempfile.TemporaryDirectory() as tmp, sync_playwright() as p:
    music = Path(tmp) / 'Music'
    (music / 'Road trip').mkdir(parents=True)
    tunes = sorted((ROOT / 'samples').glob('*.mp3'))
    shutil.copy(tunes[0], music)
    shutil.copy(tunes[1], music)
    shutil.copy(tunes[2], music / 'Road trip')
    bad = music / '02b Damaged.mp3'
    bad.write_text('not audio')
    phone_bad = Path(tmp) / '04 Damaged.mp3'
    phone_bad.write_text('not audio')
    browser = p.chromium.launch(args=['--autoplay-policy=no-user-gesture-required'])
    versions()
    phone(browser, p, 'iPhone 13', phone_bad)
    phone(browser, p, 'Pixel 7', phone_bad)
    computer(browser, music)
    browser.close()

print(f'\n{len(failed)} failed' if failed else '\nAll passed')
sys.exit(bool(failed))
