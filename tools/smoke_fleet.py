"""Offline multi-asset switching, missing-file and asset-to-asset race checks."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import Application, DesktopServer
from ship_monitor.storage import Settings
from ship_monitor.telemetry import engine

CATALOG = json.loads((ROOT / "artwork/base-hulls/catalog.json").read_text(encoding="utf-8"))
SHIPS = {code: spec["name"] for code, spec in CATALOG.items()} | {"federation_corvette": "Federal Corvette"}


def ready(page, code):
    try:
        page.wait_for_function("""code => {
          const d=window.shipMonitorView?.diagnostics();
          return d?.shipCode===code && d.renderedShipCode===code && !d.modelLoading &&
            d.modelSource==='blender-base-hull' && d.renderedModelSource==='blender-base-hull' &&
            d.modelSwitches===d.renderedModelSwitches;
        }""", arg=code, timeout=15000)
    except Exception:
        print("Model not ready:", code, page.evaluate("({diagnostics:window.shipMonitorView?.diagnostics(),toast:document.querySelector('#toast')?.textContent,selected:document.querySelector('#demo-ship')?.value})"), flush=True)
        raise
    return page.evaluate("window.shipMonitorView.diagnostics()")


def main():
    output = ROOT / "runtime/fleet-test"
    output.mkdir(parents=True, exist_ok=True)
    Settings(output / "data").save(voice_enabled=False, travel_effects=True)
    original_find = engine.find_game_pids

    def forbidden_game_access():
        raise AssertionError("Fleet demo attempted to access the game")

    engine.find_game_pids = forbidden_game_access
    app = Application(output / "data", demo=True, native=False)
    server = DesktopServer(app, ROOT / "web")
    errors, external, models = [], [], []
    app.start()
    server.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("request", lambda request: external.append(request.url) if not request.url.startswith(server.url) else None)
            page.goto(server.url)
            ready(page, "federation_corvette")
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            page.get_by_role("button", name="Reset camera", exact=True).click()
            page.wait_for_function("() => document.querySelector('#toast').hidden")
            camera = page.evaluate("window.shipMonitorView.diagnostics().camera")
            selector = page.get_by_role("combobox", name="Demo ship model")
            for code, name in SHIPS.items():
                selector.select_option(code)
                d = ready(page, code)
                assert d["camera"] == camera and d["autoRotate"] is False
                assert page.locator("#model-label").inner_text() == "BASE HULL · PROTOTYPE"
                assert name in page.locator("#model-label").get_attribute("title")
                assert "base hull" in selector.locator(f"option[value='{code}']").inner_text()
                assert page.locator("#demo-banner").is_visible()
                assert 5000 < d["triangles"] < 65000
                page.locator(".vessel-panel").screenshot(path=str(output / f"{code}.png"))
                page.get_by_role("button", name="Wireframe", exact=True).click()
                selector.select_option("sidewinder")
                page.wait_for_function("() => window.shipMonitorView.diagnostics().shipCode==='sidewinder'")
                selector.select_option(code)
                assert ready(page, code)["wireframe"] is True
                page.get_by_role("button", name="Wireframe", exact=True).click()
                page.get_by_role("combobox", name="Demo travel mode").select_option("supercruise")
                page.wait_for_function("() => window.shipMonitorView.diagnostics().travelEffectsActive")
                assert ready(page, code)["modelSource"] == "blender-base-hull"
                page.get_by_role("combobox", name="Demo travel mode").select_option("normal")
                page.wait_for_function("() => window.shipMonitorView.diagnostics().travelMode==='normal' && !window.shipMonitorView.diagnostics().travelEffectsActive")
                models.append({"code": code, "name": name, "triangles": d["triangles"], "geometries": d["geometries"]})

            lifecycle = page.evaluate("""async () => {
              const {ShipScene}=await import('./scene.js');
              const {loadBaseShip}=await import('./ship-assets.js');
              const {resolveShipProfile}=await import('./ship-models.js');
              const div=document.createElement('div'); div.style.cssText='width:400px;height:300px';
              document.body.append(div);
              const pending=[];
              const scene=new ShipScene(div,{assetLoader:(profile,{signal})=>new Promise(resolve=>pending.push({profile,signal,resolve}))});
              const state=code=>({ship:{code},mode:'demo',shield_pct:88,hull_pct:100});
              const check=(ok,message)=>{if(!ok)throw new Error(message)};
              const flush=async()=>{await Promise.resolve();await Promise.resolve()};
              try {
                scene.setAutoRotate(false); scene.setWireframe(true);
                scene.yaw=.8;scene.elevation=.6;scene.distance=13;
                scene.update(state('python'));scene.update(state('cutter'));
                check(pending[0].signal.aborted,'Switch between two assets did not abort the first request');
                const python=await loadBaseShip(resolveShipProfile('python'));
                const geometries=new Set(); python.traverse(o=>{if(o.geometry)geometries.add(o.geometry)});
                let disposed=0;for(const g of geometries)g.addEventListener('dispose',()=>disposed++);
                pending[0].resolve(python);await flush();
                check(scene.ship.userData.code==='cutter','Late Python replaced the Cutter');
                check(disposed===geometries.size,'Late asset was not disposed exactly once');
                const cutter=await loadBaseShip(resolveShipProfile('cutter'));
                pending[1].resolve(cutter);await flush();
                check(scene.ship.userData.code==='cutter'&&scene.modelStatus.source==='blender-base-hull','Current Cutter did not load');
                check(scene.wireframe&&!scene.autoRotate&&scene.yaw===.8&&scene.elevation===.6&&scene.distance===13,'Asset-to-asset swap reset controls');
                const signature=()=>JSON.stringify(scene.shipMaterials.map(m=>[m.color.toArray(),m.emissive.toArray(),m.opacity,m.transparent]));
                const before=signature();
                scene.update({...state('cutter'),shield_pct:0,hull_pct:10});
                check(!scene.shield.bubble.visible&&signature()===before,'Shield changes altered the authored hull');
                return {assetToAssetAbort:true,lateAssetDisposed:true,currentSelectionCorrect:true,viewPreserved:true,opaqueMaterialsPreserved:true};
              } finally {scene.dispose();div.remove()}
            }""")

            # One missing new GLB must not hide telemetry or claim it loaded.
            failure = browser.new_page(viewport={"width": 1420, "height": 940})
            failure.route("**/assets/ships/python.glb", lambda route: route.fulfill(status=404, body="Missing fixture asset"))
            failure.goto(server.url)
            ready(failure, "federation_corvette")
            failure.get_by_role("combobox", name="Demo ship model").select_option("python")
            failure.wait_for_function("() => window.shipMonitorView.diagnostics().modelError.length>0")
            assert failure.locator("#model-label").inner_text() == "STYLIZED · ASSET UNAVAILABLE"
            assert "Python" in failure.locator("#model-label").get_attribute("title")
            assert failure.evaluate("window.shipMonitorView.diagnostics().validTelemetry")
            failure.unroute("**/assets/ships/python.glb")
            failure.get_by_role("combobox", name="Demo ship model").select_option("cutter")
            ready(failure, "cutter")
            failure.get_by_role("combobox", name="Demo ship model").select_option("python")
            ready(failure, "python")
            failure.close()
            assert not errors, errors
            assert not external, external
            assert app.snapshot()["speech"]["enabled"] is False
            browser.close()

        sheet = Image.new("RGB", (1800, 830), "#0b121a")
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 21)
        small = ImageFont.truetype("C:/Windows/Fonts/segoeui.ttf", 15)
        for index, (code, name) in enumerate(SHIPS.items()):
            x, y = (index % 3)*600, (index // 3)*415
            image = Image.open(output / f"{code}.png").convert("RGB")
            image.thumbnail((580, 340))
            sheet.paste(image, (x+(600-image.width)//2, y+45))
            draw.text((x+18, y+8), name, font=font, fill="#bdede4")
            draw.text((x+18, y+384), "BASE HULL PROTOTYPE - public work in progress", font=small, fill="#7896a6")
        sheet.save(output / "fleet-overview.png")
        result = {"ok": True, "base_hulls": models, "lifecycle": lifecycle,
                  "missing_new_asset_fallback_and_recovery": True, "wireframe_and_travel_tested": True,
                  "errors": errors, "external_requests": external, "game_accessed": False, "audio_played": False}
        (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(json.dumps(result, indent=2))
    finally:
        server.close()
        app.close()
        engine.find_game_pids = original_find


if __name__ == "__main__":
    main()
