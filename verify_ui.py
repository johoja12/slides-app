"""Optional browser regression checks: pip install playwright; playwright install chromium."""
import base64
import importlib.util
from zipfile import ZipFile
import json
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading

from playwright.sync_api import sync_playwright, expect
from verify_motion import make_pptx
from werkzeug.security import generate_password_hash
from werkzeug.serving import WSGIRequestHandler, make_server


class QuietHandler(WSGIRequestHandler):
    def log(self, *args, **kwargs):
        pass  # Never emit bearer paths, even for synthetic shares.


with tempfile.TemporaryDirectory(prefix='slides-ui-') as temporary:
    fixture = Path(temporary)
    root = fixture / 'library'
    root.mkdir()
    for i, name in enumerate(['Alpha', 'Bravo', 'Charlie', 'Delta']):
        folder = root / name.lower()
        folder.mkdir()
        source = folder / 'index.html'
        source.write_text('<h1>Synthetic presentation</h1>')
        os.utime(source, (1700000000 + i * 86400,) * 2)
    originals = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in root.glob('*/index.html')}
    config = fixture / 'auth.json'
    config.write_text(json.dumps(dict(username='test', password_hash=generate_password_hash('synthetic-password'), session_secret=secrets.token_hex(32), share_copy_secret=secrets.token_hex(32))))
    os.environ.update(SLIDES_ROOT=str(root), SLIDES_CONFIG=str(config), SLIDES_DB=str(fixture / 'state.sqlite'))
    spec = importlib.util.spec_from_file_location('slides_ui', Path(__file__).with_name('app.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    certificate, key = fixture / 'cert.pem', fixture / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-keyout', str(key), '-out', str(certificate), '-days', '1', '-subj', '/CN=localhost'], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    server = make_server('127.0.0.1', 0, module.app, ssl_context=(str(certificate), str(key)), request_handler=QuietHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(args=['--ignore-certificate-errors'])
            context = browser.new_context(ignore_https_errors=True, viewport={'width': 1440, 'height': 1000})
            page = context.new_page()
            errors = []
            page.on('pageerror', lambda error: errors.append(str(error)))
            origin = f'https://localhost:{server.server_port}'
            page.goto(origin)
            page.get_by_label('Username').fill('test')
            page.get_by_label('Password').fill('synthetic-password')
            page.get_by_role('button', name='Sign in').click()
            expect(page.get_by_role('heading', name='Slide library')).to_be_visible()

            def row(name):
                return page.locator(f'.folder-row[data-title="{name}"]')

            def toggle(name, field):
                target = row(name)
                if not target.get_attribute('open') == '':
                    target.locator('summary').click()
                button = target.locator(f'[data-preference="{field}"]')
                before = button.get_attribute('aria-pressed')
                button.click()
                expect(button).to_have_attribute('aria-pressed', 'false' if before == 'true' else 'true')

            toggle('Bravo', 'pinned')
            toggle('Delta', 'pinned')
            toggle('Bravo', 'favorite')
            expected = {
                'name-asc': ['Bravo', 'Delta', 'Alpha', 'Charlie'],
                'name-desc': ['Delta', 'Bravo', 'Charlie', 'Alpha'],
                'modified-desc': ['Delta', 'Bravo', 'Charlie', 'Alpha'],
                'modified-asc': ['Bravo', 'Delta', 'Alpha', 'Charlie'],
            }
            for mode, order in expected.items():
                page.locator(f'[data-sort="{mode}"]').click()
                assert page.locator('.folder-row').evaluate_all('(rows)=>rows.map(row=>row.dataset.title)') == order
                assert row('Bravo').get_attribute('open') == ''
            page.get_by_role('button', name='Favorites only').click()
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            page.get_by_role('searchbox').fill('missing')
            expect(page.locator('#empty')).to_be_visible()
            page.get_by_role('searchbox').fill('bravo')
            expect(row('Bravo')).to_be_visible()
            page.reload()
            expect(page.get_by_role('button', name='Favorites only')).to_have_attribute('aria-pressed', 'true')
            expect(page.locator('[data-sort="modified-asc"]')).to_have_attribute('aria-pressed', 'true')
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            row('Bravo').locator('summary').click()
            toggle('Bravo', 'favorite')
            expect(page.locator('#empty')).to_be_visible()
            expect(page.get_by_role('button', name='Favorites only')).to_be_focused()
            page.get_by_role('button', name='Favorites only').click()
            # Failed saves leave the previous state intact and announce a retry.
            page.route('**/preferences/*', lambda route: route.fulfill(status=500, body='failed'))
            row('Alpha').locator('summary').click()
            row('Alpha').locator('[data-preference="favorite"]').click()
            expect(page.locator('#preference-status')).to_contain_text('Could not save')
            expect(row('Alpha').locator('[data-preference="favorite"]')).to_have_attribute('aria-pressed', 'false')
            page.unroute('**/preferences/*')
            for width in [1440, 390, 320]:
                page.set_viewport_size({'width': width, 'height': 1000})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                for button in page.locator('.sort-button').all():
                    assert button.bounding_box()['height'] >= 40
            # Keyboard activation and mobile persistence use the same accessible buttons.
            page.locator('[data-sort="name-desc"]').focus()
            page.keyboard.press('Space')
            expect(page.locator('[data-sort="name-desc"]')).to_have_attribute('aria-pressed', 'true')
            toggle('Alpha', 'favorite')
            page.reload()
            row('Alpha').locator('summary').click()
            expect(row('Alpha').locator('[data-preference="favorite"]')).to_have_attribute('aria-pressed', 'true')
            page.screenshot(path='/tmp/slides-library-mobile.png', full_page=True)
            page.set_viewport_size({'width': 1440, 'height': 1000})
            page.screenshot(path='/tmp/slides-library-desktop.png', full_page=True)
            # Tags combine with favorites and survive reloads without closing folders.
            target=row('Alpha')
            target.locator('input[name="tags"]').fill('  Launch , COFFEE ')
            target.locator('.tag-editor button').click()
            expect(page.locator('[data-tag="coffee"]')).to_be_visible()
            expect(target).to_have_attribute('data-tags','["coffee","launch"]')
            page.locator('[data-tag="coffee"]').click()
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            page.get_by_role('button',name='Favorites only').click()
            expect(target).to_be_visible()
            page.reload()
            expect(page.locator('[data-tag="coffee"]')).to_have_attribute('aria-pressed','true')
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            page.get_by_role('button',name='Favorites only').click()
            page.locator('[data-tag="coffee"]').click()
            # Manage tags provides discoverable counts, safe actions and filter-preserving rename/merge.
            page.locator('[data-tag="coffee"]').click()
            page.locator('#manage-tags').click()
            manager=page.get_by_role('dialog',name='Manage tags',exact=True)
            expect(manager).to_be_visible()
            manager.get_by_label('Search tags').fill('cof')
            expect(manager.locator('[data-managed-tag]')).to_have_count(1)
            expect(manager.locator('[data-managed-tag="coffee"]')).to_contain_text('1 presentation')
            manager.get_by_role('button',name='Refresh tags',exact=True).click()
            expect(manager.locator('#tag-manager-status')).to_contain_text('Tag list refreshed')
            manager.get_by_role('button',name='Rename tag coffee',exact=True).click()
            expect(manager.get_by_label('New tag name')).to_be_focused()
            manager.get_by_label('New tag name').fill('')
            expect(manager.get_by_role('button',name='Save name',exact=True)).to_be_disabled()
            manager.get_by_label('New tag name').fill('caffeine')
            page.route('**/tags',lambda route:route.fulfill(status=503,content_type='application/json',body='{"error":"Temporary save failure. Try again."}'))
            manager.get_by_role('button',name='Save name',exact=True).click()
            expect(manager.locator('#tag-manager-status')).to_contain_text('Temporary save failure')
            expect(manager.locator('[data-managed-tag="coffee"]')).to_be_visible()
            page.unroute('**/tags')
            manager.get_by_role('button',name='Save name',exact=True).click()
            expect(manager.locator('#tag-manager-status')).to_contain_text('renamed')
            page.keyboard.press('Escape')
            expect(page.locator('#manage-tags')).to_be_focused()
            expect(page.locator('[data-tag="caffeine"]')).to_have_attribute('aria-pressed','true')
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            page.locator('#manage-tags').click()
            manager.get_by_role('button',name='Rename tag caffeine',exact=True).click()
            manager.get_by_label('New tag name').fill('launch')
            expect(manager).to_contain_text('without duplicates')
            manager.get_by_role('button',name='Merge tags',exact=True).click()
            expect(manager.locator('#tag-manager-status')).to_contain_text('merged')
            page.keyboard.press('Escape')
            expect(row('Alpha')).to_have_attribute('data-tags','["launch"]')
            expect(page.locator('[data-tag="launch"]')).to_have_attribute('aria-pressed','true')
            page.locator('#manage-tags').click()
            manager.get_by_role('button',name='Delete tag launch',exact=True).click()
            expect(manager).to_contain_text('Presentation files remain intact')
            expect(manager.get_by_role('button',name='Cancel',exact=True)).to_be_focused()
            manager.get_by_role('button',name='Cancel',exact=True).click()
            expect(manager.get_by_role('button',name='Delete tag launch',exact=True)).to_be_focused()
            manager.get_by_role('button',name='Delete tag launch',exact=True).click()
            manager.get_by_role('button',name='Delete tag',exact=True).click()
            expect(manager.get_by_role('heading',name='No tags yet')).to_be_visible()
            page.keyboard.press('Escape')
            expect(page.locator('.folder-row:visible')).to_have_count(4)
            # Large tag sets stay compact while active filters remain visible.
            csrf=page.locator('.app-header input[name="csrf"]').input_value()
            response=context.request.post(origin+'/tags/alpha',form={'csrf':csrf,'tags':','.join(f'topic {i:02}' for i in range(10))})
            assert response.status==200
            page.reload()
            expect(page.locator('[data-tag]')).to_have_count(8)
            page.get_by_role('button',name='Show all 10',exact=True).click()
            expect(page.locator('[data-tag]')).to_have_count(10)
            page.locator('[data-tag="topic 09"]').click()
            page.get_by_role('button',name='Show fewer',exact=True).click()
            expect(page.locator('[data-tag="topic 09"]')).to_be_visible()
            expect(page.locator('.folder-row:visible')).to_have_count(1)
            page.locator('#clear-tag-filters').click()
            expect(page.locator('.folder-row:visible')).to_have_count(4)
            page.locator('#manage-tags').click()
            for width in (1440,390,320):
                page.set_viewport_size({'width':width,'height':1000})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
                assert manager.evaluate('(dialog)=>dialog.scrollWidth<=dialog.clientWidth')
            page.screenshot(path='/tmp/slides-tag-manager-mobile.png',full_page=True)
            page.set_viewport_size({'width':1440,'height':1000})
            page.screenshot(path='/tmp/slides-tag-manager-desktop.png',full_page=True)
            page.keyboard.press('Escape')
            assert context.request.post(origin+'/tags/alpha',form={'csrf':csrf,'tags':''}).status==200
            page.reload()
            # Vue sharing uses accessible dialogs, scoped JSON requests and persistent selection.
            expect(page.locator('#app')).to_have_attribute('data-mounted','vue')
            row('Alpha').locator('summary').click()
            row('Alpha').locator('.share-form button[type="submit"]').click()
            expect(page.get_by_role('dialog')).to_be_visible()
            expect(page.get_by_role('dialog').get_by_label('Share URL')).to_have_value(__import__('re').compile(r'https://localhost:.*?/s/'))
            page.keyboard.press('Escape')
            expect(page.get_by_role('dialog')).not_to_be_visible()
            expect(row('Alpha').locator('.share-form button[type="submit"]')).to_be_focused()
            row('Bravo').locator('summary').click()
            row('Bravo').locator('.share-form button[type="submit"]').click()
            expect(page.get_by_role('dialog')).to_be_visible()
            page.keyboard.press('Escape')
            page.goto(origin+'/shares')
            expect(page.locator('#app')).to_have_attribute('data-mounted','vue')
            expect(page.locator('#share-rows tr')).to_have_count(2)
            page.locator('.row-check').first.check()
            page.locator('#share-search').fill('does not exist')
            expect(page.locator('#selection')).to_contain_text('1 selected (1 hidden by filters)')
            page.locator('#share-search').fill('')
            page.locator('#bulk-revoke').click()
            expect(page.get_by_role('dialog')).to_be_visible()
            page.get_by_role('dialog').get_by_role('button',name='Cancel',exact=True).click()
            expect(page.locator('#bulk-revoke')).to_be_focused()
            page.locator('#bulk-revoke').click()
            page.get_by_role('dialog').get_by_role('button',name='Revoke links',exact=True).click()
            expect(page.get_by_role('dialog')).not_to_be_visible()
            expect(page.locator('#share-rows tr[data-status="Revoked"]')).to_have_count(1)
            page.locator('#bulk-delete').click()
            page.get_by_role('dialog').get_by_role('button',name='Delete records',exact=True).click()
            expect(page.locator('#share-rows tr')).to_have_count(1)
            for width in (1440,390,320):
                page.set_viewport_size({'width':width,'height':1000})
                assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
            # Mobile upload and immutable history controls.
            page.goto(origin+'/upload')
            page.locator('#deck-name').fill('browser-upload')
            page.locator('#deck-files').set_input_files({'name':'index.html','mimeType':'text/html','buffer':b'<h1>Browser upload synthetic topic</h1>'})
            page.locator('#publish').click()
            expect(page.get_by_role('heading',name='Browser Upload',exact=True)).to_be_visible()
            expect(page.get_by_role('heading',name='Revision',exact=False)).to_be_visible()
            assert not (root/'browser-upload').exists()
            # Failed history actions retain current state and allow a successful retry.
            page.route('**/history/browser-upload',lambda route: route.fulfill(status=409,content_type='application/json',body='{"error":"Another window changed this revision. Reload before retrying."}') if route.request.method=='POST' else route.continue_())
            page.get_by_role('button',name='Save a snapshot').click()
            expect(page.get_by_role('status')).to_contain_text('Another window changed')
            page.unroute('**/history/browser-upload')
            page.get_by_role('button',name='Save a snapshot').click()
            expect(page.get_by_role('status')).to_contain_text('Version history updated')
            page.goto(origin+'/search?q=browser')
            expect(page.locator('.search-result')).to_have_count(1)
            # Supported canvas adapter: two windows, private notes, next preview and reconnect.
            canvas=root/'canvas';canvas.mkdir()
            (canvas/'index.html').write_text('<h1 id="position">First</h1><script>const slides = [];slides.push({h:"First"},{h:"Second"});let idx=0;function go(i){idx=Math.max(0,Math.min(1,i));document.querySelector("#position").textContent=slides[idx].h;location.hash=String(idx+1)}function fit(){}</script>')
            page.goto(origin+'/view/canvas/index.html')
            with page.expect_popup() as opened:
                page.locator('#presenter-link').click()
            presenter=opened.value
            expect(presenter.locator('#connection')).to_contain_text('Audience connected')
            presenter.locator('#private-notes').fill('Private first line\nPrivate second line')
            presenter.locator('#notes-form button').click()
            expect(presenter.locator('#notes-status')).to_have_text('Notes saved.')
            presenter.locator('#next').click()
            expect(presenter.locator('#position')).to_have_text('2 / 2')
            expect(page.frame_locator('iframe').locator('#position')).to_have_text('Second')
            expect(presenter.locator('#active-note')).to_have_text('Private second line')
            assert 'Private second line' not in page.content()
            presenter.locator('#previous').click()
            expect(presenter.frame_locator('#next-preview').locator('#position')).to_have_text('Second')
            page.reload()
            expect(presenter.locator('#position')).to_have_text('1 / 2')
            expect(presenter.locator('#connection')).to_contain_text('Audience connected')
            presenter.locator('#next').click()
            expect(page.frame_locator('iframe').locator('#position')).to_have_text('Second')
            presenter.reload()
            expect(presenter.locator('#private-notes')).to_have_value('Private first line\nPrivate second line')
            expect(presenter.locator('#connection')).to_contain_text('Audience connected')
            presenter.evaluate('window.open=()=>null')
            presenter.locator('#open-audience').click()
            expect(presenter.locator('#connection')).to_contain_text('Popup blocked')
            presenter.close()
            # On-demand export preserves DOM slide order and leaves the viewed slide selected.
            html_export = root / 'html-export'
            html_export.mkdir()
            html_source = html_export / 'index.html'
            html = ('<style>[data-pptx-slide]{position:relative;background:'
                    'radial-gradient(circle at left top, red, transparent 65%),'
                    'radial-gradient(circle at right top, blue, transparent 65%), black}'
                    '[data-pptx-slide]::before{content:"";position:absolute;bottom:0;left:0;'
                    'width:100px;height:60px;background:radial-gradient(ellipse at left bottom,lime,transparent 95%)}'
                    '</style><section data-slide data-pptx-slide="1" style="width:320px;height:180px">'
                    '<h1 data-pptx-animation="fade-in" data-pptx-text="First slide">First slide</h1></section>'
                    '<section data-slide style="width:320px;height:180px"><h1>Second slide</h1></section>')
            html_source.write_text(html)
            original_html = (html_source.read_bytes(), html_source.stat().st_mtime_ns)
            view = origin + '/view/html-export/index.html'
            for width in (1440, 390):
                page.set_viewport_size({'width': width, 'height': 900})
                page.goto(view + '#2')
                deck = page.frame_locator('iframe')
                expect(deck.locator('section').get_by_text('Second slide')).to_be_visible()
                button = page.get_by_role('button', name='Download PPTX')
                if width == 1440:
                    page.route('**/html-pptx-motion/**', lambda route: route.fulfill(
                        status=422, content_type='application/json', body='{"error":"Synthetic conversion failure"}'))
                    button.click()
                    expect(page.get_by_role('status')).to_contain_text('Synthetic conversion failure')
                    expect(button).to_be_enabled()
                    page.unroute('**/html-pptx-motion/**')
                with page.expect_download() as pending:
                    button.click()
                assert pending.value.suggested_filename == 'Html Export.pptx'
                with ZipFile(pending.value.path()) as pptx:
                    first = pptx.read('ppt/slides/slide1.xml')
                    assert b'First slide' in first and b'<p:timing>' in first
                    assert first.index(b'<p:pic>') < first.index(b'First slide')
                    image = next(name for name in pptx.namelist() if name.startswith('ppt/media/') and name.endswith('.png'))
                    pixels = page.evaluate("""async (src) => {
                      const img = new Image(); img.src = src; await img.decode();
                      const canvas = document.createElement('canvas');
                      canvas.width = img.width; canvas.height = img.height;
                      const ctx = canvas.getContext('2d'); ctx.drawImage(img, 0, 0);
                      return [[2, 2], [img.width - 3, 2], [2, img.height - 3]]
                        .map(([x,y]) => Array.from(ctx.getImageData(x,y,1,1).data));
                    }""", 'data:image/png;base64,' + base64.b64encode(pptx.read(image)).decode())
                    assert all(pixel[channel] > 220 for channel, pixel in enumerate(
                        [pixels[0], pixels[2], pixels[1]])), pixels
                    assert b'Second slide' in pptx.read('ppt/slides/slide2.xml')
                expect(deck.locator('section').get_by_text('Second slide')).to_be_visible()
                expect(deck.locator('section').get_by_text('First slide')).to_be_hidden()
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert (html_source.read_bytes(), html_source.stat().st_mtime_ns) == original_html
            with module.app.test_request_context():
                revision = module.checkpoint('html-export')
            html_source.write_text('<h1>New current deck</h1>')
            historical = origin + f'/r/{revision}/view/html-export/index.html'
            page.goto(historical)
            with page.expect_download() as pending:
                page.get_by_role('button', name='Download PPTX').click()
            with ZipFile(pending.value.path()) as pptx:
                assert b'First slide' in pptx.read('ppt/slides/slide1.xml')
                assert b'Second slide' in pptx.read('ppt/slides/slide2.xml')
            page.goto(view)
            with page.expect_download() as pending:
                page.get_by_role('button', name='Download PPTX').click()
            with ZipFile(pending.value.path()) as pptx:
                assert b'New current deck' in pptx.read('ppt/slides/slide1.xml')
                assert 'ppt/slides/slide2.xml' not in pptx.namelist()
            motion_url = origin + f'/r/{revision}/html-pptx-motion/html-export/index.html'
            assert context.request.post(motion_url, max_redirects=0).status == 400
            anonymous = playwright.request.new_context(ignore_https_errors=True)
            try:
                assert anonymous.post(motion_url, max_redirects=0).status == 302
            finally:
                anonymous.dispose()
            page.goto(view + '?audience=1')
            expect(page.get_by_role('button', name='Download PPTX')).to_have_count(0)
            linked = make_pptx(html_export / 'index.pptx')
            original_pptx = linked.read_bytes()
            for width in (1440, 390):
                page.set_viewport_size({'width': width, 'height': 900})
                page.goto(view)
                expect(page.get_by_role('link', name='Download PPTX')).to_have_count(0)
                with page.expect_download() as pending:
                    page.get_by_role('button', name='Download PPTX').click()
                with ZipFile(pending.value.path()) as pptx:
                    assert b'New current deck' in pptx.read('ppt/slides/slide1.xml')
            assert linked.read_bytes() == original_pptx
            page.goto(origin)
            row('Html Export').locator('summary').click()
            expect(row('Html Export').get_by_role('link', name='Download PPTX')).to_have_count(0)
            expect(row('Html Export').get_by_role('link', name='Present')).to_be_visible()

            # Native animation editor: actual download, failure feedback, saved plans and mobile layout.
            motion=root/'motion-fixture';motion.mkdir();source=make_pptx(motion/'demo.pptx')
            original=(source.read_bytes(),source.stat().st_mtime_ns)
            page.goto(origin)
            row('Motion Fixture').locator('summary').click()
            row('Motion Fixture').get_by_role('button',name='Animated PPTX').click()
            dialog=page.get_by_role('dialog',name='Native PowerPoint animations')
            expect(dialog.get_by_text('Editable objects · Slide 1')).to_be_visible()
            dialog.get_by_role('button',name='Animate object 2 on slide 1',exact=True).click()
            expect(dialog.get_by_text('Animation steps · 1')).to_be_visible()
            dialog.get_by_role('button',name='Move path',exact=True).click()
            dialog.get_by_label('Duration (ms)',exact=True).fill('900')
            for width in (1440,390,320):
                page.set_viewport_size({'width':width,'height':1000})
                assert dialog.evaluate('(el)=>el.scrollWidth <= el.clientWidth'), 'Animation dialog overflow'
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            page.screenshot(path='/tmp/slides-motion-mobile.png')
            page.set_viewport_size({'width':1440,'height':1000})
            page.route('**/motion/motion-fixture/demo.pptx',lambda route:route.fulfill(status=422,content_type='application/json',body='{"error":"Synthetic validation failure"}'))
            dialog.get_by_role('button',name='Download animated PowerPoint').click()
            expect(dialog.get_by_role('status')).to_contain_text('Synthetic validation failure')
            page.unroute('**/motion/motion-fixture/demo.pptx')
            with page.expect_download() as pending:
                dialog.get_by_role('button',name='Download animated PowerPoint').click()
            downloaded=fixture/'downloaded.pptx';pending.value.save_as(downloaded)
            import zipfile
            with zipfile.ZipFile(downloaded) as archive:
                assert b'animMotion' in archive.read('ppt/slides/slide2.xml')
            expect(dialog.get_by_role('status')).to_contain_text('Plan saved separately')
            page.screenshot(path='/tmp/slides-motion-desktop.png')
            dialog.get_by_role('button',name='Close dialog').click()
            row('Motion Fixture').get_by_role('button',name='Animated PPTX').click()
            expect(dialog.get_by_text('Animation steps · 1')).to_be_visible()
            expect(dialog.get_by_role('button',name='Move path',exact=True)).to_have_attribute('aria-pressed','true')
            dialog.get_by_role('button',name='Close dialog').click()
            assert (source.read_bytes(),source.stat().st_mtime_ns)==original
            assert not errors, errors
            context.close()
            browser.close()
        assert all((p.read_bytes(), p.stat().st_mtime_ns) == original for p, original in originals.items())
        print('Vue browser checks passed: all sort modes, pins, filters, tags, dialogs, bulk selection/actions, upload/history failures, search, keyboard, desktop/mobile, private notes, HTML-sourced PPTX downloads, multi-window reload/reconnect and unchanged originals')
    finally:
        server.shutdown()
        thread.join(timeout=5)
