"""Exercise the actual Today button across years, delayed data, resizes and repeated clicks."""
import json
from datetime import datetime
from pathlib import Path
import sys
import tempfile
import time
from urllib.parse import urlencode

import verify_project_navigation as nav
from v6_store import ZONE


def check(dist):
    day = datetime.now(ZONE).date().isoformat()
    current = day[:4]
    slots = {f"Model {i}":i for i in range(41)}
    fixture = [dict(day=day,host="fixture",model=m,calls=1,measured=1,value=1) for m in slots]
    fixture[0].update(calls=2, measured=1)
    fixture[1].update(measured=0, value=None)
    failure = {"partial": False, "request": False, "quota": False}
    app = nav.QApplication([])
    with tempfile.TemporaryDirectory() as directory:
        project = Path(directory)
        handle = nav.ServerHandle(project,dist_dir=dist,hosts_override={})
        service = handle.app.state.service
        original = service.dispatch

        def dispatch(method,path,query,data):
            if path == "usage/antigravity-quota":
                if failure["quota"]:
                    return dict(groups=[], refreshed_at=None, error="请打开已登录的 Antigravity 桌面端，再刷新额度。")
                return dict(groups=[{"name":"Group", "5h":0, "weekly":None}], refreshed_at=None, error=None)
            if path == "usage/account-limits":
                if failure["quota"]:
                    return dict(ok=False, error="读取失败")
                return dict(codex=dict(source="fixture", observed_at=None, meters=[dict(minutes=10080, remaining=51)]),
                            opencode=dict(source="fixture", observed_at=None, meters=[], budgets=[dict(spent=20, limit=30)]))
            if path != "usage/atlas":
                return original(method,path,query,data)
            if failure["request"]:
                return dict(ok=False, error="读取失败")
            annual = query.get("view") == "contributions"
            active = query["month"].startswith(current) and annual
            if annual:
                time.sleep(0.12)
            headers = [dict(path=str(project),name="Usage",status="ready",days=fixture if active else [])]
            if failure["partial"]:
                headers.append(dict(path="unavailable", name="Unavailable", status="unavailable", days=[]))
            if active:
                headers.append(dict(path="long",name="Long project name "*10,status="empty",days=[]))
                headers.append(dict(path="@unassigned",name="未标注项目",status="empty",days=[]))
                headers.append(dict(path="real-project",name="未标注项目",status="empty",days=[]))
            rows=[]
            if query.get("view")=="hours" and query.get("month","").startswith(current):
                rows=[dict(project=str(project),host="fixture",hour=9,model="Model 0",calls=2,measured=1,value=6),
                      dict(project=str(project),host="fixture",hour=9,model="Model 1",calls=1,measured=0,value=None),
                      dict(project=str(project),host="fixture",hour=9,model="Model 2",calls=1,measured=1,value=0)]
                if query.get("source")=="workbench":
                    rows=rows[:1]
            calls = [dict(id="fixture",recorded_at=day+"T09:00:00+08:00",host="fixture",model="Original Model",outcome="completed",input=1,output=2)]
            if query.get("project") and not annual:
                headers[0]["days"] = [dict(calls=1)]
            return dict(model_slots=slots if active else {},hours=rows,calls=calls,
                        billing=[dict(company="Original Company",amounts={"WorkBuddy 积分":2},missing=0,calls=1),
                                 dict(company="未识别公司",amounts={"USD（OpenCode 记录）":1},missing=0,calls=1)],
                        errors=["读取失败"] if failure["partial"] else [],projects=headers,
                        available_projects=[dict(path=p["path"],name=p["name"]) for p in headers])


        service.dispatch = dispatch
        view = nav.view = nav.QWebEngineView()
        view.resize(1400,850)
        view.show()
        handle.start()
        try:
            loaded, load_loop = [], nav.QEventLoop()
            def ready(ok):
                loaded.append(ok)
                load_loop.quit()
            view.loadFinished.connect(ready)
            view.load(nav.QUrl(f"http://127.0.0.1:{handle.port}/?"+urlencode({"nonce":handle.auth_nonce})))
            nav.QTimer.singleShot(15000, load_loop.quit)
            load_loop.exec()
            view.loadFinished.disconnect(ready)
            assert loaded == [True], "Usage page did not load"
            nav.until("!!document.querySelector('.hub-path')")
            nav.js("document.documentElement.dataset.trayUsage='all';window.dispatchEvent(new Event('workbench:usage'))")
            nav.until("!!document.querySelector('.model-scale button')")
            for language in ("en", "zh-CN"):
                nav.js("document.documentElement.lang=" + json.dumps(language) +
                       ";window.dispatchEvent(new Event('workbench:appearance'))")
                nav.until("document.querySelector('.atlas-project-scope')?.getAttribute('aria-label') " +
                          ("!== '项目范围'" if language == "en" else "=== '项目范围'"))
                for path, expected in (("@unassigned", "Unassigned project" if language == "en" else "未标注项目"),
                                       ("real-project", "未标注项目")):
                    label = nav.js(f"""document.querySelector('.atlas-project-scope option[value="{path}"]')?.textContent""")
                    assert label == expected, (language, path, expected, label)
                assert nav.js("""(() => {
                    const scope = document.querySelector('.atlas-project-scope');
                    const expected = 16 * parseFloat(getComputedStyle(document.documentElement).fontSize);
                    return !!scope && Math.abs(scope.getBoundingClientRect().width - expected) < 1;
                })()"""), language
                labels = nav.js("[...document.querySelectorAll('.model-scale button b,.band-cell')].map(e=>e.title || e.textContent).join('\\n')")
                if language == "en":
                    assert not any('\u4e00' <= c <= '\u9fff' for c in labels), "English dynamic usage labels contain Chinese"
                    assert "unmetered" in labels and "Unmeasured" in labels
                else:
                    assert "条未计量" in labels and "无记录" in labels
            nav.js("""window.press=label=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent===label).click();
                window.selected=()=>document.querySelector('.band-cell[aria-pressed=true]');
                window.cal=()=>document.querySelector('.contrib-scroll');
                window.frame=()=>cal().parentElement;
                window.labels=()=>Array.from(cal().querySelectorAll('.weekday'),e=>{
                    const box=e.getBoundingClientRect(), parent=cal().getBoundingClientRect();
                    return [Math.round(box.left-parent.left),Math.round(box.top-parent.top)];
                });
                window.edges=()=>['::before','::after'].map(p=>getComputedStyle(frame(),p).opacity).join(',');
                window.visibleDay=()=>{const a=selected()?.getBoundingClientRect(),b=cal()?.getBoundingClientRect();
                    return !!a && !!b && a.width>0 && a.left>=cal().querySelector('.weekday-rail').getBoundingClientRect().right-1 && a.right<=b.right+1;};""")
            nav.until("!!document.querySelector('select[aria-label=项目范围] option[value=long]')")
            nav.js("""const scope = document.querySelector('select[aria-label=项目范围]');
                scope.value = 'long'; scope.dispatchEvent(new Event('change',{bubbles:true}));""")
            nav.until("document.querySelector('select[aria-label=项目范围]').value === 'long'")
            nav.js("document.documentElement.dataset.trayUsage='all';window.dispatchEvent(new Event('workbench:usage'))")
            nav.until("document.querySelector('select[aria-label=项目范围]')?.value === '' && !!document.querySelector('.model-scale button')")
            for width, height in ((1920, 1080), (2560, 1440)):
                view.resize(width, height)
                nav.wait(150)
                assert nav.js("""(() => {
                    const card = document.querySelector('.atlas-visuals > .contrib-card');
                    const end = card.querySelector('.model-scale').getBoundingClientRect().bottom;
                    const cell = card.querySelector('.band-cell').getBoundingClientRect();
                    const pane = document.querySelector('.usage-workspace').clientWidth;
                    return card.clientWidth > .9*pane && cell.width >= (innerWidth >= 2400 ? 32 : 22)
                        && card.getBoundingClientRect().bottom - end < 40 && Math.abs(cell.width-cell.height)<2;
                })()"""), f"Annual activity card sizing at {width}"
            for width, zoom in [(1660,1),(1000,1.25),(760,1.25)]:
                view.resize(width,830)
                view.setZoomFactor(zoom)
                nav.js("""window.controlWidths=()=>JSON.stringify([...document.querySelectorAll('.atlas-filters select,.atlas-year-buttons button')].map(e=>e.offsetWidth));""")
                nav.js("press('上一年')")
                nav.until("selected()?.dataset.date.startsWith("+json.dumps(str(int(current)-1))+")")
                previous_widths = nav.js("controlWidths()")
                nav.js("press('回到今天')")
                nav.until("selected()?.dataset.date==="+json.dumps(day)+" && visibleDay()")
                assert nav.js("cal().clientWidth>0 && selected().getBoundingClientRect().width>=13.9")
                assert nav.js("document.querySelectorAll('.model-scale button').length===41")
                assert nav.js("controlWidths()")==previous_widths
                assert nav.js("selected().querySelectorAll('i').length===41 && Array.from(selected().querySelectorAll('i')).every(e=>e.getBoundingClientRect().height>0 && e.getBoundingClientRect().width>0)")
                nav.until("edges()===[Number(cal().scrollLeft>1),Number(cal().scrollWidth-cal().clientWidth-cal().scrollLeft>1)].join(',')")
            nav.until("document.querySelector('.atlas-day-summary')?.textContent.includes('工作台调用：2 次')")
            nav.js("""const metric=document.querySelector('[aria-label=地图指标]');metric.value='output_tokens';
                metric.dispatchEvent(new Event('change',{bubbles:true}));""")
            nav.until("document.querySelector('.chart-peak')?.textContent.includes('输出 Token')")
            nav.js("""window.hoverHour=h=>{const svg=document.querySelector('.hour-chart svg');svg.scrollIntoView({block:'center'});const r=svg.getBoundingClientRect();
                svg.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,clientX:r.left+r.width*(40+h*690/23)/760,clientY:r.top+r.height/2}));};
                window.tip=()=>document.querySelector('.chart-tooltip')?.textContent||'';hoverHour(9)""")
            nav.until("tip().includes('Model 0') && tip().includes('1 条未计量') && !tip().includes('Model 3')")
            assert nav.js("Array.from(document.querySelectorAll('.chart-tooltip>div')).some(el=>el.textContent==='Model 20')")
            nav.js("document.documentElement.lang='en';window.dispatchEvent(new Event('workbench:appearance'));hoverHour(9)")
            nav.until("tip().includes('Model 06 (1 unmeasured)') && tip().includes('Model 11 unmeasured')")
            nav.js("document.documentElement.lang='zh-CN';window.dispatchEvent(new Event('workbench:appearance'))")
            nav.js("hoverHour(11)")
            nav.until("tip().includes('该小时无记录') && !tip().includes('未知')")
            assert nav.js("document.querySelector('.chart-peak').textContent.includes('09:00')")
            # Keep track of the three weekday labels while the dates scroll under them.
            nav.js("frame().style.width='130px'")
            nav.until("cal().scrollWidth>cal().clientWidth && visibleDay()")
            nav.js("cal().scrollLeft=0")
            nav.until("edges()==='0,1'")
            fixed = nav.js("JSON.stringify(labels())")
            assert all(abs(x)<=1 for x,_ in json.loads(fixed))
            for position,expected in (("(cal().scrollWidth-cal().clientWidth)/2","1,1"),("cal().scrollWidth","1,0")):
                nav.js("cal().scrollLeft="+position)
                nav.until("edges()==="+json.dumps(expected))
                assert nav.js("JSON.stringify(labels())")==fixed
            assert nav.js("getComputedStyle(frame(),'::before').pointerEvents==='none' && getComputedStyle(frame(),'::after').pointerEvents==='none'")
            nav.js("const x=selected().getBoundingClientRect().left-cal().getBoundingClientRect().left+cal().scrollLeft;cal().scrollLeft=x<cal().scrollWidth/2 ? cal().scrollWidth : 0")
            nav.until("!visibleDay()")
            nav.js("press('回到今天')")
            nav.until("visibleDay()")
            nav.until("edges()===[Number(cal().scrollLeft>1),Number(cal().scrollWidth-cal().clientWidth-cal().scrollLeft>1)].join(',')")
            nav.js("frame().style.removeProperty('width')")
            nav.until("visibleDay()")
            nav.js("press('账号额度')")
            nav.until("document.querySelectorAll('.account-quota meter').length===3")
            assert nav.js("Array.from(document.querySelectorAll('.account-quota meter'),m=>m.value+'/'+m.max).sort().join(',')==='0/100,20/30,51/100'")
            nav.js("press('刷新')")
            nav.until("document.querySelectorAll('.account-quota meter').length===3")
            failure["quota"] = True
            nav.js("document.documentElement.lang='en';window.dispatchEvent(new Event('workbench:appearance'))")
            nav.until("document.querySelector('.account-quota header button')?.textContent==='Refresh'")
            nav.js("document.querySelector('.account-quota header button').click()")
            nav.until("document.querySelector('.account-quota [role=status]')?.textContent==='Open the signed-in Antigravity desktop app, then refresh the quota.'")
            nav.until("document.querySelector('.account-quota [role=alert]')?.textContent==='Read failed'")
            nav.js("document.documentElement.lang='zh-CN';window.dispatchEvent(new Event('workbench:appearance'))")
            nav.until("document.querySelector('.account-quota [role=status]')?.textContent==='请打开已登录的 Antigravity 桌面端，再刷新额度。'")
            nav.until("document.querySelector('.account-quota [role=alert]')?.textContent==='读取失败'")
            failure["quota"] = False
            nav.js("press('用量与明细')")
            nav.until("!!selected()")
            for language in ("en", "zh-CN"):
                nav.js("document.documentElement.lang=" + json.dumps(language) +
                       ";window.dispatchEvent(new Event('workbench:appearance'))")
                expected_total = "Total" if language == "en" else "合计"
                nav.until("document.querySelector('tfoot th')?.textContent==="+json.dumps(expected_total))
                assert nav.js("document.querySelector('tbody th')?.textContent==='Original Company'")
                fee_rows = nav.js("JSON.stringify([...document.querySelector('tfoot').closest('table').rows].slice(1).map(row=>[row.cells[0].textContent,row.cells[1].textContent]))")
                credit, usd, unknown = ("WorkBuddy credits", "USD (recorded by OpenCode)", "Unknown company") if language == "en" else ("WorkBuddy 积分", "USD（OpenCode 记录）", "未识别公司")
                assert json.loads(fee_rows) == [["Original Company", "2 "+credit], [unknown, "1 "+usd],
                                               [expected_total, "2 "+credit+" / 1 "+usd]], fee_rows
                nav.js("document.querySelector('.project-detail-row[data-state=active]').click()")
                expected_headers = ["Time", "Host / Model", "Input", "Output", "Result"] if language == "en" else ["时间", "宿主 / 型号", "输入", "输出", "结果"]
                nav.until("JSON.stringify([...document.querySelectorAll('.contrib-card:last-child thead th')].map(e=>e.textContent))==="+json.dumps(json.dumps(expected_headers,ensure_ascii=False,separators=(',',':'))))
                assert nav.js("document.querySelector('.contrib-card:last-child tbody')?.textContent.includes('Original Model')")
                nav.js("document.querySelector('button[data-drill-project=\"\"]').click()")
                nav.until("!!document.querySelector('.project-detail-row')")
                failure["partial"] = True
                nav.js("document.querySelector('.atlas-filters button[aria-label]').click()")
                expected_partial = "1 projects failed to read" if language == "en" else "1 个项目读取失败"
                nav.until("document.querySelector('.atlas-day-summary')?.textContent.includes("+json.dumps(expected_partial)+")")
                alerts = nav.js("[...document.querySelectorAll('.contributions [role=alert],.contributions [role=status]')].map(e=>e.textContent).join('\\n')")
                if language == "en":
                    assert not any('\u4e00' <= c <= '\u9fff' for c in alerts), alerts
                failure["partial"] = False
                failure["request"] = True
                nav.js("document.querySelector('.atlas-filters button[aria-label]').click()")
                nav.until("document.querySelectorAll('.contributions [role=alert]').length>=3")
                expected_error = "Read failed" if language == "en" else "读取失败"
                nav.until("[...document.querySelectorAll('.contributions [role=alert]')].every(e=>e.textContent==="+json.dumps(expected_error)+")")
                failure["request"] = False
                nav.js("document.querySelector('.atlas-filters button[aria-label]').click()")
                nav.until("!!document.querySelector('.project-detail-row')")
            print("Passed: bilingual totals, detail headers, partial reports and request errors; original company/model names preserved.")
            print("Passed: calendar navigation, sizing, painted band geometry, ledger count, hourly coverage and peak.")
        finally:
            view.close()
            handle.stop()


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
