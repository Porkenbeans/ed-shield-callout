"""Offline Edge regression checks for the private Corvette asset and its lifecycle."""
from __future__ import annotations

import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import Application, DesktopServer
from ship_monitor.telemetry import engine


def ready(page, code="federation_corvette"):
    page.wait_for_function("code => {const d=window.shipMonitorView?.diagnostics(); return d && d.shipCode===code && d.renderedShipCode===code && !d.modelLoading && d.renderedModelSwitches===d.modelSwitches;}", arg=code)
    if code == "federation_corvette":
        page.wait_for_function("() => window.shipMonitorView.diagnostics().modelSource==='blender-base-hull'")
    return page.evaluate("window.shipMonitorView.diagnostics()")


def main():
    output = ROOT / "runtime" / "base-hull-test"
    output.mkdir(parents=True, exist_ok=True)
    old_find = engine.find_game_pids

    def forbidden_game_access():
        raise AssertionError("Base-hull demo attempted to access the game")

    engine.find_game_pids = forbidden_game_access
    app = Application(output / "data", demo=True, native=False)
    server = DesktopServer(app, ROOT / "web")
    errors, remote_requests = [], []
    app.start()
    server.start()
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page(viewport={"width": 1420, "height": 940}, device_scale_factor=1)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda event: errors.append(event.text) if event.type == "error" else None)
            page.on("request", lambda request: remote_requests.append(request.url)
                    if not request.url.startswith(server.url) else None)
            page.goto(server.url)
            first = ready(page)
            assert first["accuracy"] == "reference-prototype"
            assert first["triangles"] > 5000
            assert page.locator("#model-label").inner_text() == "BASE HULL · PROTOTYPE"
            assert page.locator("#demo-banner").is_visible()
            page.get_by_role("button", name="Auto-rotate", exact=True).click()
            page.screenshot(path=str(output / "corvette-dashboard.png"), full_page=True)
            page.locator(".vessel-panel").screenshot(path=str(output / "corvette-model.png"))
            for _ in range(5):
                page.get_by_role("combobox", name="Demo ship model").select_option("sidewinder")
                assert ready(page, "sidewinder")["accuracy"] == "stylized"
                page.get_by_role("combobox", name="Demo ship model").select_option("federation_corvette")
                ready(page)
            last = ready(page)
            assert last["geometries"] <= first["geometries"] + 3, (first, last)
            # Direct scene instances make otherwise narrow async races repeatable.
            # This is test code only; the app exposes no mutation API for its view.
            lifecycle = page.evaluate("""async () => {
              const {ShipScene}=await import('./scene.js');
              const {loadBaseShip}=await import('./ship-assets.js');
              const {resolveShipProfile}=await import('./ship-models.js');
              const element=document.createElement('div');
              element.style.cssText='width:400px;height:300px;position:fixed;left:-500px;top:0';
              document.body.append(element);
              const check=(condition,message)=>{if(!condition)throw new Error(message)};
              const flush=async()=>{await Promise.resolve();await Promise.resolve();};
              const pending=[];
              const scene=new ShipScene(element,{assetLoader:(profile,{signal})=>new Promise(resolve=>pending.push({profile,signal,resolve}))});
              const state=code=>({ship:{code},mode:'demo',shield_pct:88,hull_pct:100});
              const watchDisposal=ship=>{
                const geometries=new Set();let disposed=0;
                ship.traverse(o=>{if(o.geometry)geometries.add(o.geometry)});
                for(const g of geometries)g.addEventListener('dispose',()=>disposed++);
                return ()=>disposed===geometries.size;
              };
              try {
                scene.update(state('federation_corvette'));
                scene.setAutoRotate(false);scene.setWireframe(true);scene.yaw=.91;scene.elevation=.68;scene.distance=13.1;
                scene.update(state('sidewinder'));
                check(pending[0].signal.aborted,'Previous asset request was not aborted');
                const late=await loadBaseShip(resolveShipProfile('federation_corvette'));
                const lateDisposed=watchDisposal(late);
                pending[0].resolve(late);await flush();
                check(scene.ship.userData.code==='sidewinder','Late Corvette overwrote the current Sidewinder');
                check(lateDisposed(),'Late parsed model was not disposed exactly once');
                scene.update(state('federation_corvette'));
                const current=await loadBaseShip(resolveShipProfile('federation_corvette'));
                pending[1].resolve(current);await flush();
                check(scene.modelStatus.source==='blender-base-hull','Current model did not replace its placeholder');
                check(scene.wireframe && !scene.autoRotate,'Model load lost view controls');
                check(scene.yaw===.91 && scene.elevation===.68 && scene.distance===13.1,'Model load reset camera');
                const signature=()=>JSON.stringify(scene.shipMaterials.map(m=>[m.color.toArray(),m.emissive.toArray(),m.opacity,m.transparent]));
                const before=signature();
                scene.update({...state('federation_corvette'),shield_pct:0,hull_pct:5});
                check(!scene.shield.bubble.visible,'Shield bubble did not respond to zero shields');
                scene.update({...state('federation_corvette'),mode:'stale',shield_pct:null,hull_pct:null});
                check(signature()===before,'Telemetry overwrote authored opaque materials');
                check(scene.shipMaterials.every(m=>m.opacity===1&&!m.transparent),'Base hull became a translucent fallback');
                scene.update(state('sidewinder'));scene.update(state('federation_corvette'));
                const switches=scene.modelSwitches;
                scene.dispose();
                check(pending[2].signal.aborted,'Disposal did not abort loading');
                const afterClose=await loadBaseShip(resolveShipProfile('federation_corvette'));
                const afterCloseDisposed=watchDisposal(afterClose);
                pending[2].resolve(afterClose);await flush();
                check(afterCloseDisposed() && scene.modelSwitches===switches,'Closed view accepted or leaked a late model');
              } finally {if(!scene.disposed)scene.dispose();element.remove();}
              const failureElement=document.createElement('div');
              failureElement.style.cssText='width:400px;height:300px';
              document.body.append(failureElement);
              const failure=new ShipScene(failureElement,{assetLoader:async()=>{throw new Error('Fixture missing asset')}});
              try {
                failure.update(state('federation_corvette'));await flush();
                check(failure.modelStatus.error==='Fixture missing asset','Asset failure was hidden');
                check(failure.ship.userData.accuracy==='stylized'&&failure.valid,'Fallback lost identity or telemetry');
              } finally {failure.dispose();failureElement.remove();}
              return {lateSelectionDisposed:true,lateAfterCloseDisposed:true,cameraPreserved:true,
                wireframePreserved:true,opaqueMaterialsPreserved:true,shieldStillResponds:true,
                failureFallsBackExplicitly:true};
            }""")
            assert not errors, errors
            assert not remote_requests, remote_requests
            result = {"ok": True, "first": first, "last": last, "lifecycle": lifecycle,
                      "external_requests": remote_requests, "errors": errors, "game_accessed": False}
            (output / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
            print(json.dumps(result, indent=2))
            browser.close()
    finally:
        server.close()
        app.close()
        engine.find_game_pids = old_find


if __name__ == "__main__":
    main()
