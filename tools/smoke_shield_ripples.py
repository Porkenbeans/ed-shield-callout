"""Headless/software-rendered ripple checks: no native windows, game access or audio.

Uses fixture telemetry and a manually controlled animation clock. Only the
loopback test server is started; Application.start()/main() are never called.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from PIL import Image, ImageChops, ImageStat
from playwright.sync_api import sync_playwright


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    output = (args.output or root / "runtime/shield-ripple-test").resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(root))

    from app import Application, DesktopServer
    from ship_monitor.journal import ShipMetadata, status_details
    from ship_monitor.storage import Settings
    from ship_monitor.telemetry import engine

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Headless ripple test attempted game access or audio playback")

    engine.find_game_pids = forbidden
    engine.ProcessMemory.open = forbidden
    engine.KokoroTts = forbidden
    Settings(output / "data").save(voice_enabled=False, shield_ripples=True)
    app = Application(output / "data", demo=True, native=False)
    metadata = ShipMetadata()
    metadata.apply({"event": "Loadout", "Ship": "federation_corvette", "ShipIdent": "TEST-01"})
    sample = engine.ShieldSample(.9, 1, 7000, None, 1, 2, time.monotonic())
    app.monitor._publish(sample, metadata, status_details(None, 0), demo=True, generation=0, shields_up=True)
    server = DesktopServer(app, root / "web")
    server.start()
    errors, external = [], []
    result = {"ok": False, "headed_windows_opened": False, "game_accessed": False, "audio_played": False}
    try:
        with sync_playwright() as playwright:
            # SwiftShader avoids borrowing the GPU from a foreground game.
            browser = playwright.chromium.launch(channel="msedge", headless=True,
                args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
            context = browser.new_context(viewport={"width": 800, "height": 600}, device_scale_factor=1)
            context.on("page", lambda page: page.on("pageerror", lambda error: errors.append(str(error))))
            page = context.new_page()
            page.on("console", lambda event: errors.append(event.text) if event.type == "error" else None)
            page.on("request", lambda request: external.append(request.url)
                    if not request.url.startswith(server.url) else None)
            page.route("**/ripple-fixture", lambda route: route.fulfill(content_type="text/html",
                body='<html style="background:#080d14"><body><div id="stage" style="width:780px;height:570px"></div></body></html>'))
            page.goto(server.url + "ripple-fixture")
            page.evaluate("""async () => {
              const {ShipScene} = await import('./scene.js');
              const scene = new ShipScene(document.querySelector('#stage'));
              scene.renderer.setAnimationLoop(null);
              scene.setAutoRotate(false);
              const fixture = {scene, clock:0, code:'federation_corvette', pct:90,
                state(pct, extra={}) {
                  this.pct = pct;
                  return {mode:'demo', shield_pct:pct, hull_pct:100, shield_max_mj:7000,
                    shields_up:true, ship:{code:this.code,ident:'TEST-01'}, shield_epoch:1,
                    last_sample_at:100+this.clock, ...extra};
                },
                sample(clock, pct, extra={}) {this.clock=clock;scene.update(this.state(pct,extra))},
                render(clock) {
                  this.clock=clock;scene.lastFrame=0;scene.frame(100);
                  return scene.diagnostics();
                },
                materials() {return JSON.stringify(scene.shipMaterials.map(m=>[
                  m.color.toArray(),m.emissive.toArray(),m.opacity,m.transparent,m.wireframe]))}
              };
              scene.ripples.now=()=>fixture.clock;
              window.fixture=fixture;
              fixture.sample(0,90);fixture.render(0);
            }""")
            page.wait_for_function("() => !fixture.scene.modelStatus.loading && fixture.scene.modelStatus.source==='blender-base-hull'")
            before = page.evaluate("""() => {
              const gl=fixture.scene.renderer.getContext();
              const debug=gl.getExtension('WEBGL_debug_renderer_info');
              return {materials:fixture.materials(),d:fixture.render(0),
                graphics:debug?gl.getParameter(debug.UNMASKED_RENDERER_WEBGL):gl.getParameter(gl.RENDERER)};
            }""")
            assert "swiftshader" in before["graphics"].lower(), "Test is not using the software renderer"
            active = page.evaluate("""() => {
              fixture.sample(.15,87);
              return fixture.render(.5);
            }""")
            assert active["shieldRipplesActive"] and active["shieldRippleEvents"] == 1
            assert not active["shieldRippleDirectional"]
            page.screenshot(path=str(output / "ripple-on.png"))
            page.evaluate("() => {fixture.scene.ripples.observe(fixture.state(87),false);fixture.render(.5)}")
            page.screenshot(path=str(output / "ripple-off.png"))
            with Image.open(output / "ripple-on.png") as on, Image.open(output / "ripple-off.png") as off:
                delta = ImageChops.difference(on.convert("RGB"), off.convert("RGB"))
                assert delta.getbbox(), "Shader uniforms changed but no ripple reached the rendered image"
                result["rendered_pixel_change"] = round(sum(ImageStat.Stat(delta).mean), 4)
            assert page.evaluate("fixture.materials()") == before["materials"]
            assert page.evaluate("fixture.render(.5).geometries") == before["d"]["geometries"]
            assert page.evaluate("fixture.render(.5).calls") == before["d"]["calls"]

            checks = page.evaluate("""() => {
              const check=(ok,message)=>{if(!ok)throw new Error(message)};
              const active=()=>fixture.scene.diagnostics().shieldRipplesActive;
              fixture.sample(.6,87);fixture.sample(.8,83);fixture.render(.9);
              check(active(),'Reenabled ripple missing');
              fixture.sample(1,83,{mode:'stale',shield_pct:null});
              check(!active(),'Stale shield retained a ripple');
              fixture.sample(1.1,20);check(!active(),'Reconnect invented damage');
              fixture.sample(1.3,15);fixture.render(1.4);check(active(),'Fresh damage missing');
              fixture.sample(1.5,10,{shields_up:false});
              check(!active()&&!fixture.scene.shield.bubble.visible,'Offline shield retained its effect');
              fixture.sample(1.6,90);fixture.sample(1.8,85);fixture.render(1.9);
              Object.defineProperty(document,'hidden',{configurable:true,value:true});
              document.dispatchEvent(new Event('visibilitychange'));
              check(!active(),'Hidden page retained a wave');
              Object.defineProperty(document,'hidden',{configurable:true,value:false});
              document.dispatchEvent(new Event('visibilitychange'));
              fixture.sample(2.1,40);check(!active(),'Visibility restore replayed damage');
              fixture.sample(2.3,35);fixture.render(2.4);check(active(),'Visible fresh damage missing');
              return {staleClears:true,reconnectRebaselines:true,shieldsDownClears:true,visibilityResets:true};
            }""")
            page.emulate_media(reduced_motion="reduce")
            page.wait_for_function("() => fixture.scene.reducedMotion")
            assert not page.evaluate("fixture.scene.diagnostics().shieldRipplesActive")
            assert not page.evaluate("() => {fixture.sample(2.6,30);return fixture.render(2.7).shieldRipplesActive}")
            page.emulate_media(reduced_motion="no-preference")
            page.wait_for_function("() => !fixture.scene.reducedMotion")
            assert not page.evaluate("() => {fixture.sample(2.8,25);return fixture.render(2.8).shieldRipplesActive}")

            ships = []
            for index, code in enumerate(("python", "krait_mkii", "anaconda", "cutter", "cobramkiii")):
                clock = 3 + index
                page.evaluate("([code,clock]) => {fixture.code=code;fixture.sample(clock,90);fixture.render(clock)}", [code, clock])
                page.wait_for_function("code => fixture.scene.ship.userData.code===code && !fixture.scene.modelStatus.loading", arg=code)
                assert not page.evaluate("fixture.scene.diagnostics().shieldRipplesActive")
                d = page.evaluate("clock => {fixture.sample(clock+.2,85);return fixture.render(clock+.5)}", clock)
                assert d["shieldRipplesActive"] and d["modelSource"] == "blender-base-hull"
                ships.append(code)
            page.evaluate("fixture.scene.dispose()")

            # The real settings button goes through the real HTTP action handler.
            ui = context.new_page()
            ui.set_viewport_size({"width": 1060, "height": 740})
            ui.goto(server.url)
            ui.get_by_role("button", name="Open settings", exact=True).click()
            toggle = ui.get_by_role("switch", name="Shield damage ripples", exact=True)
            toggle.click()
            ui.wait_for_function("() => document.querySelector('#ripple-toggle').getAttribute('aria-checked')==='false'")
            assert not app.settings.values["shield_ripples"]
            toggle.click()
            ui.wait_for_function("() => document.querySelector('#ripple-toggle').getAttribute('aria-checked')==='true'")
            assert Settings(output / "data").values["shield_ripples"] is True
            assert "not hit locations or shot direction" in ui.get_by_role("dialog").inner_text()
            assert not ui.evaluate("document.documentElement.scrollWidth>innerWidth")
            assert app.snapshot()["speech"]["enabled"] is False
            browser.close()
            assert not errors and not external, (errors, external)
            result.update(ok=True, shader_compiled_and_visible=True, geometry_and_draw_count_unchanged=True,
                          authored_materials_unchanged=True, **checks, reduced_motion_suppresses=True,
                          six_hulls_tested=["federation_corvette", *ships], saved_toggle_verified=True,
                          javascript_errors=errors, external_requests=external, renderer=before["graphics"])
    finally:
        server.close()
        app.close()
        (output / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
