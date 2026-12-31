"""Exercise the installed dashboard with synthetic shield samples and a controlled clock."""
from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageChops
from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--output', type=Path, default=Path(__file__).resolve().parents[1] / 'runtime/shield-cycle')
    args = parser.parse_args()
    root, out = args.root.resolve(), args.output.resolve()
    out.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root))
    from app import Application, DesktopServer
    from ship_monitor import telemetry
    from ship_monitor.journal import ShipMetadata, status_details
    from ship_monitor.storage import Settings

    now = 0.0
    clock = SimpleNamespace(monotonic=lambda: 100 + now, time=lambda: 1800000000 + now)
    with TemporaryDirectory(dir=out) as temp, patch.object(telemetry, 'time', clock):
        # Start only the web server. The game reader and speech engine stay off.
        app = Application(Path(temp), demo=True, native=False)
        server = DesktopServer(app, root / 'web')
        ship = ShipMetadata()
        ship.apply({'event': 'Loadout', 'Ship': 'federation_corvette', 'ShipName': 'Asteria', 'ShipIdent': 'SM-001'})
        detail = status_details({'Flags': 0, 'Pips': [4, 4, 4]}, 0)

        def publish(pct, up):
            sample = telemetry.engine.ShieldSample(pct / 100, 0.96, 7000, None, 1, 2, clock.monotonic())
            app.monitor._publish(sample, ship, detail, demo=True, generation=0, shields_up=up)

        def advance(t, pct=None, up=True):
            nonlocal now
            now = t
            page.evaluate('t => window.shieldClock = t', t)
            if pct is not None:
                publish(pct, up)
                page.wait_for_function('p => Number(document.querySelector("#shield-pct").textContent) === p', arg=pct)

        def wait_for(condition):
            page.wait_for_function('() => { const d=window.shipMonitorView?.diagnostics(); return d && (' + condition + '); }')

        def capture(name):
            page.screenshot(path=str(out / f'{name}.png'), full_page=True)
            return Image.open(io.BytesIO(page.locator('#ship-stage').screenshot())).convert('RGB')

        server.start()
        try:
            publish(16, True)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(channel='msedge', headless=True,
                    args=['--use-angle=swiftshader', '--enable-unsafe-swiftshader'])
                page = browser.new_page(viewport={'width': 1420, 'height': 940}, locale='en-US', reduced_motion='no-preference')
                page.set_default_timeout(10000)
                errors = []
                page.on('pageerror', lambda err: errors.append(str(err)))
                page.on('console', lambda msg: errors.append(msg.text) if msg.type == 'error' else None)
                page.add_init_script('window.shieldClock=0; performance.now=()=>window.shieldClock*1000;')
                page.goto(server.url)
                wait_for("d.renderedModelSource==='blender-base-hull' && d.shieldOnline && !d.shieldTransition")
                page.locator('#rotate-button').click()
                advance(0.2, 0, False)
                wait_for("d.shieldTransition==='collapse' && !d.shieldOnline && !d.shieldRipplesActive")
                advance(0.65)
                wait_for('d.shieldTransitionProgress > 0.35')
                red = capture('collapse')
                advance(1.4, 12, False)
                wait_for('!d.shieldVisible && !d.shieldTransition')
                assert page.locator('#recharge-eta').text_content() == 'Offline'
                offline = capture('offline')
                advance(1.8, 50)
                wait_for("d.shieldTransition==='restore' && d.shieldOnline")
                advance(2.55)
                wait_for('d.shieldTransitionProgress > 0.5')
                blue = capture('restore')
                for image, channel in [(red, 'R'), (blue, 'B')]:
                    delta = ImageChops.subtract(image.getchannel(channel), offline.getchannel(channel))
                    assert sum(delta.histogram()[32:]) > 2500, 'Transition did not visibly reach the screen'
                advance(2.8, 52)
                assert page.locator('#recharge-eta').text_content() == 'Measuring…'
                advance(3.8, 54)
                wait_for('!d.shieldTransition && d.shieldVisible')
                advance(4.8, 56)
                assert page.locator('#recharge-eta').text_content() == '≈ 00:22'
                capture('recharging')
                advance(5.2, 51)
                assert page.locator('#recharge-eta').text_content() == 'Paused'
                page.set_viewport_size({'width': 1060, 'height': 740})
                assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
                page.locator('#settings-button').click()
                toggle = page.get_by_role('switch', name='Shield transitions', exact=True)
                toggle.click()
                page.wait_for_function("() => document.querySelector('#transition-toggle').getAttribute('aria-checked')==='false'")
                saved = Settings(Path(temp)).values
                assert not saved['shield_transitions'] and saved['shield_ripples'] and not saved['voice_enabled']
                advance(5.4, 0, False)
                wait_for('!d.shieldOnline && !d.shieldTransition && !d.shieldVisible')
                toggle.click()
                page.wait_for_function("() => document.querySelector('#transition-toggle').getAttribute('aria-checked')==='true'")
                page.locator('#close-settings').click()
                page.emulate_media(reduced_motion='reduce')
                advance(5.8, 90)
                wait_for('d.shieldVisible && !d.shieldTransition')
                advance(6.2, 100)
                assert page.locator('#recharge-eta').text_content() == 'Full'
                assert not errors, errors
                browser.close()
                print('PASS: visible collapse and restoration, offline rebuild, recharge countdown, damage reset,')
                print('      saved motion toggle, reduced motion, full charge and narrow layout. Screens:', out)
        finally:
            server.close()
            app.close()


if __name__ == '__main__':
    main()
