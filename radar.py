"""内置大单雷达：独立 WebView2 进程，避免网页阻塞 Tk 盯盘线程。"""
import ctypes
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

from app_paths import resource_path
from windows_shell import normalize_window_size

RADAR_RESOURCE = "大单雷达功能加强整合版.html"


def radar_html(data_dir):
    from stock_search import StockSearch
    search = StockSearch(data_dir / "stock_catalog.json")
    pinyin = json.loads(resource_path("stock_pinyin.json").read_text(encoding="utf-8"))
    rows = [[s.code, s.name, s.initials.lower(), pinyin.get(s.name, "")]
            for s in {**search.bundled, **search.cached}.values()]
    catalog = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    page = resource_path(RADAR_RESOURCE).read_text(encoding="utf-8")
    return page.replace('<script id="stockCatalog" type="application/json">',
                        '<script id="stockCatalog" type="application/json">' + catalog, 1)


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as output:
            temporary = Path(output.name)
            json.dump(value, output, ensure_ascii=False, indent=2)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def radar_size(data_dir, available):
    try:
        saved = normalize_window_size(json.loads((Path(data_dir) / "radar-window.json").read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        saved = None
    size = saved or {"width": 1280, "height": 800, "maximized": False}
    return dict(size, width=max(1, min(size["width"], available[0])),
                height=max(1, min(size["height"], available[1])))


def radar_code(code):
    if not isinstance(code, str) or not re.fullmatch(r"(?:(?:sh|sz|bj))?[0-9]{6}", code):
        raise ValueError("大单雷达需要 6 位股票代码")
    return code[-6:]


def query_script(code):
    code = radar_code(code)
    return """(() => {
        const input = document.getElementById('codeInput');
        const button = document.getElementById('btnQuery');
        const chart = document.getElementById('btnChart');
        if (!input || !button || !chart) throw new Error('内置雷达缺少查询控件');
        input.value = %s;
        input.dispatchEvent(new Event('input', {bubbles:true}));
        chart.click();
        button.click();
        return {code:input.value, stock:STOCK, queries:QUERY_SEQ};
    })()""" % json.dumps(code)


class RadarLauncher:
    def __init__(self, root, data_dir, on_error):
        self.root, self.data_dir, self.on_error = root, Path(data_dir), on_error
        self.children = []
        self.by_code = {}
        self.timer = None

    def open(self, code):
        code = radar_code(code)
        existing = self.by_code.get(code)
        if existing:
            process, session = existing
            if process.poll() is None and not (session / "closing").exists():
                self.activate(session)
                return
            self.by_code.pop(code, None)
        directory = self.data_dir / "radar-sessions"
        directory.mkdir(parents=True, exist_ok=True)
        session = Path(tempfile.mkdtemp(prefix="radar-", dir=directory))
        command = [sys.executable]
        if not getattr(sys, "frozen", False):
            command.append(str(Path(__file__).resolve().with_name("app.py")))
        command += ["--radar", code, str(self.data_dir), str(session), str(os.getpid())]
        try:
            process = subprocess.Popen(command, creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except OSError:
            session.rmdir()
            raise
        self.children.append((process, session))
        self.by_code[code] = (process, session)
        if self.timer is None:
            self.timer = self.root.after(500, self.poll)

    @staticmethod
    def activate(session):
        # 启动尚未完成时请求仍保留，子窗口显示后会处理，不会重复创建进程。
        try:
            info = json.loads((session / "window.json").read_text(encoding="utf-8"))
            if os.name == "nt" and type(info.get("pid")) is int and info["pid"] > 0:
                ctypes.windll.user32.AllowSetForegroundWindow(info["pid"])
        except (OSError, ValueError, TypeError):
            pass
        write_json(session / "activate.json", {"request": time.time_ns()})

    @staticmethod
    def cleanup(session):
        for name in ("stop", "error.json", "activate.json", "window.json", "closing"):
            (session / name).unlink(missing_ok=True)
        try:
            session.rmdir()
        except OSError:
            pass

    def poll(self):
        self.timer = None
        remaining = []
        for process, session in self.children:
            if process.poll() is None:
                remaining.append((process, session))
                continue
            if process.returncode:
                try:
                    detail = json.loads((session / "error.json").read_text(encoding="utf-8"))["error"]
                except (OSError, ValueError, KeyError):
                    detail = f"雷达窗口启动失败，退出码 {process.returncode}"
                self.on_error(detail)
            self.cleanup(session)
        self.children = remaining
        alive = {id(process) for process, _ in remaining}
        self.by_code = {code: entry for code, entry in self.by_code.items() if id(entry[0]) in alive}
        if remaining:
            self.timer = self.root.after(500, self.poll)

    def close(self):
        if self.timer is not None:
            self.root.after_cancel(self.timer)
            self.timer = None
        for process, session in self.children:
            (session / "stop").touch()
            def reap(child=process, directory=session):
                try:
                    child.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    child.terminate()
                    child.wait(timeout=5)
                self.cleanup(directory)
            threading.Thread(target=reap, daemon=False).start()
        self.children = []
        self.by_code.clear()


def run_radar(code, data_dir, session=None, parent_pid=None, test_report=None):
    """只在子进程主线程启动 WebView；该入口在应用单实例检查之前分发。"""
    code = radar_code(code)
    data_dir = Path(data_dir)
    import webview
    from webview.guilib import initialize
    if initialize("edgechromium").renderer != "edgechromium":
        raise RuntimeError("未找到 Microsoft Edge WebView2 Runtime")
    from System import Action
    from System.Drawing import Icon, Size
    from System.Windows.Forms import FormWindowState, Screen

    # pythonnet 的 WinForms 类型在显式引用程序集之后才可导入。
    area = Screen.PrimaryScreen.WorkingArea
    size = radar_size(data_dir, (area.Width, area.Height))
    window = webview.create_window(f"大单雷达 · {code}", html=radar_html(data_dir),
                                  width=size["width"], height=size["height"], resizable=True,
                                  min_size=(min(640, area.Width), min(400, area.Height)),
                                  maximized=size["maximized"], background_color="#0d0d0d", text_select=True)
    closed = threading.Event()
    ready = threading.Event()
    bounds_ready = threading.Event()
    failure = []
    last_state = [None]

    def sample():
        result = [None]
        def read():
            form = window.native
            if form.WindowState == FormWindowState.Minimized:
                return
            bounds = form.RestoreBounds if form.WindowState == FormWindowState.Maximized else form.Bounds
            result[0] = {"width": int(bounds.Width), "height": int(bounds.Height),
                    "maximized": form.WindowState == FormWindowState.Maximized}
        window.native.Invoke(Action(read))
        return result[0]

    def save():
        state = sample()
        if state and state != last_state[0]:
            write_json(data_dir / "radar-window.json", state)
            last_state[0] = state
        return state or last_state[0]

    def loaded():
        try:
            window.evaluate_js("document.head.insertAdjacentHTML('beforeend', '<style>#status{display:block!important;flex-basis:100%;margin-top:6px}</style>')")
            if test_report:
                # 模拟北京时间 15:05，验证休市时打开窗口仍会查询一次。
                window.evaluate_js("Date.now=()=>Date.UTC(2026,11,1,7,5)")
                window.evaluate_js("""window.radarRequests=[]; window.fetch=(url, options)=>{
                    radarRequests.push(url);
                    return Promise.resolve({ok:true,json:()=>Promise.resolve(url.includes('mainMonitorDetail') ?
                    {errorcode:0,title:{stockcode:'688172',stockname:'燕东微'},list:[
                    {ctime:'10:15:30',nature:'主力主买',volume:'1000手',avgprice:'25',money:2500000}]} : {})});};""")
            result = window.evaluate_js(query_script(code))
            if result["code"] != code or result["stock"] != code:
                raise RuntimeError("雷达股票代码填入失败")
            ready.set()
        except Exception:
            failure.append(traceback.format_exc())
            ready.set()
            window.destroy()

    def shown():
        def icon():
            form = window.native
            form.Icon = Icon(str(resource_path("app.ico")))
            # WinForms 启动会自动按 DPI 放大一次，保存的物理尺寸在显示后精确还原。
            form.WindowState = FormWindowState.Normal
            form.Size = Size(size["width"], size["height"])
            if size["maximized"]:
                form.WindowState = FormWindowState.Maximized
        try:
            window.native.Invoke(Action(icon))
            if session:
                write_json(Path(session) / "window.json", {"pid": os.getpid(),
                           "hwnd": int(window.native.Handle.ToInt64()), "code": code})
        finally:
            bounds_ready.set()

    def closing():
        try:
            if session:
                (Path(session) / "closing").touch()
            save()
        except Exception:
            failure.append(traceback.format_exc())
        closed.set()

    def activate():
        def bring_to_front():
            form = window.native
            if form.WindowState == FormWindowState.Minimized:
                form.WindowState = FormWindowState.Normal
            form.Show()
            previous_topmost = form.TopMost
            form.TopMost = True
            form.TopMost = previous_topmost
            form.BringToFront()
            form.Activate()
            if os.name == "nt":
                user = ctypes.windll.user32
                user.SetForegroundWindow.argtypes = [ctypes.c_void_p]
                user.SetForegroundWindow(int(form.Handle.ToInt64()))
        window.native.Invoke(Action(bring_to_front))

    def supervise():
        handle = None
        activation = None
        if parent_pid and os.name == "nt":
            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.OpenProcess.argtypes = [ctypes.c_ulong, ctypes.c_int, ctypes.c_ulong]
            kernel.OpenProcess.restype = ctypes.c_void_p
            kernel.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
            kernel.CloseHandle.argtypes = [ctypes.c_void_p]
            handle = kernel.OpenProcess(0x100000, False, int(parent_pid))
        try:
            while not closed.wait(.25):
                if ((session and (Path(session) / "stop").exists())
                        or (parent_pid and (not handle or kernel.WaitForSingleObject(handle, 0) == 0))):
                    window.destroy()
                    return
                if bounds_ready.is_set():
                    if session:
                        try:
                            request = json.loads((Path(session) / "activate.json").read_text(encoding="utf-8"))["request"]
                        except (OSError, ValueError, KeyError):
                            request = None
                        if request is not None and request != activation:
                            activate()
                            activation = request
                    save()
        except Exception:
            if not closed.is_set():
                failure.append(traceback.format_exc())
                window.destroy()
        finally:
            if handle:
                kernel.CloseHandle(handle)

    def check():
        try:
            if not ready.wait(25) or not bounds_ready.wait(5) or failure:
                raise RuntimeError("雷达页面加载失败：" + "".join(failure))
            deadline = time.monotonic() + 5
            result = None
            while time.monotonic() < deadline:
                result = window.evaluate_js("({code:codeInput.value,stock:STOCK,queries:QUERY_SEQ,rows:ALL.length,requests:radarRequests,chart:chartPanel.classList.contains('open'),chartSelected:btnChart.getAttribute('aria-pressed'),statisticsHidden:document.querySelector('.right').classList.contains('stat-collapsed')})")
                if result["rows"] == 1:
                    break
                time.sleep(.1)
            assert result["code"] == code and result["stock"] == code and result["queries"] >= 1 and result["rows"] == 1, result
            assert any("stockcode=" + code in url for url in result["requests"]), result
            assert result["chart"] and result["chartSelected"] == "true" and result["statisticsHidden"], result
            def page_state():
                return window.evaluate_js("({queries:QUERY_SEQ,busy:QUERY_BUSY,enabled:AUTO_REFRESH_ENABLED,interval:RADAR_REFRESH_MS,lhb:LHB_SEQ,stock:STOCK,input:codeInput.value,rows:ALL.length})")

            def wait_page(predicate, seconds=5):
                limit = time.monotonic() + seconds
                while time.monotonic() < limit:
                    state = page_state()
                    if predicate(state):
                        return state
                    time.sleep(.05)
                raise AssertionError("雷达自动刷新等待超时：" + str(page_state()))

            closed_state = page_state()
            time.sleep(1.2)
            assert closed_state["queries"] == 1 and page_state()["queries"] == 1, page_state()
            # 切换到北京时间工作日 09:30，验证恢复自动刷新。
            window.evaluate_js("Date.now=()=>Date.UTC(2026,11,1,1,30);scheduleRadarRefresh()")
            first_refresh = page_state()
            refreshed = wait_page(lambda state: state["queries"] >= first_refresh["queries"] + 2 and not state["busy"])
            assert refreshed["interval"] == 1000 and refreshed["lhb"] == first_refresh["lhb"], refreshed
            # 输入新代码尚未点击查询时，自动刷新仍针对当前已确认的股票。
            window.evaluate_js("codeInput.value='000001'")
            wait_page(lambda state: state["queries"] > refreshed["queries"] and not state["busy"])
            editing = page_state()
            assert editing["stock"] == code and editing["input"] == "000001", editing
            window.evaluate_js("codeInput.value=" + json.dumps(code))
            # 模拟请求超过一秒：自动轮询不能取消或重叠启动它。
            held = window.evaluate_js("""(() => {
                window.radarOriginalFetch=window.fetch;
                window.radarHold=true;
                window.fetch=(url,opt)=>{
                    if(radarHold && url.includes('mainMonitorDetail')){
                        radarHold=false;
                        return new Promise(resolve=>{
                            window.radarHeldResolve=()=>radarOriginalFetch(url,opt).then(resolve);
                        });
                    }
                    return radarOriginalFetch(url,opt);
                };
                query(); return {queries:QUERY_SEQ};
            })()""")
            time.sleep(1.3)
            slow = page_state()
            assert slow["busy"] and slow["queries"] == held["queries"], slow
            window.evaluate_js("radarHeldResolve();window.fetch=radarOriginalFetch")
            wait_page(lambda state: not state["busy"] and state["queries"] > held["queries"])
            # 一次网络失败后，下一秒仍会重试并恢复。
            failed = window.evaluate_js("""(() => {
                window.radarFailOnce=true;
                window.fetch=(url,opt)=>{
                    if(radarFailOnce && url.includes('mainMonitorDetail')){
                        radarFailOnce=false; return Promise.reject(new Error('offline fixture'));
                    }
                    return radarOriginalFetch(url,opt);
                };
                query(true); return {queries:QUERY_SEQ};
            })()""")
            wait_page(lambda state: not state["busy"] and state["queries"] > failed["queries"])
            window.evaluate_js("window.fetch=radarOriginalFetch;btnClear.click()")
            cleared = page_state()
            time.sleep(1.2)
            stopped = page_state()
            assert not stopped["enabled"] and stopped["queries"] == cleared["queries"] and stopped["rows"] == 0, stopped
            search_test = window.evaluate_js("""(() => {
                const input=document.getElementById('codeInput'), list=document.getElementById('stockOptions');
                const type=value=>{input.focus();input.value=value;input.dispatchEvent(new Event('input'))};
                const key=value=>input.dispatchEvent(new KeyboardEvent('keydown',{key:value}));
                type('GZMT');
                const initials=list.firstElementChild?.dataset.code;
                type('guizhoumaotai');
                key('Enter');
                const full=STOCK;
                type('60051');
                key('ArrowDown');
                const selected=list.querySelector('[aria-selected=true]')?.dataset.code;
                key('Enter');
                const keyboard=selected===STOCK;
                type('平安银行');
                list.firstElementChild.click();
                const click=STOCK;
                type('no-such-stock');key('Enter');
                return {initials,full,keyboard,click,noMatch:STOCK===click && list.hidden};
            })()""")
            assert search_test == dict(initials="600519", full="600519", keyboard=True,
                                       click="000001", noMatch=True), search_test
            result["stock_search"] = search_test
            window.evaluate_js(query_script(code))
            wait_page(lambda state: not state["busy"] and state["rows"] == 1)
            result["automatic_refresh"] = {"interval_ms": 1000, "repeated_requests": True,
                "slow_request_not_cancelled": True, "error_recovery": True,
                "editing_code_preserved": True, "no_repeated_lhb": True,
                "clear_pauses_and_query_resumes": True}
            initial = sample()
            window.resize(min(1010, area.Width), min(660, area.Height))
            time.sleep(.8)
            state = save()
            assert state["width"] == min(1010, area.Width) and state["height"] == min(660, area.Height), state
            window.maximize()
            time.sleep(.3)
            maximized = save()
            assert maximized == dict(state, maximized=True), maximized
            window.minimize()
            time.sleep(.2)
            assert save() == maximized, "最小化不能覆盖正常窗口尺寸"
            window.restore()
            time.sleep(.3)
            window.restore()
            time.sleep(.3)
            state = save()
            assert state["width"] == min(1010, area.Width) and not state["maximized"], state
            write_json(test_report, {"success": True, "frozen": bool(getattr(sys, "frozen", False)),
                                    "initial": initial, "saved": state, "page": result,
                                    "html_sha256": hashlib.sha256(resource_path(RADAR_RESOURCE).read_bytes()).hexdigest(),
                                    "resource": str(resource_path(RADAR_RESOURCE))})
        except Exception:
            failure.append(traceback.format_exc())
            write_json(test_report, {"success": False, "error": "".join(failure)})
        finally:
            window.destroy()

    window.events.loaded += loaded
    window.events.shown += shown
    window.events.closing += closing
    window.events.closed += closed.set

    def background():
        threading.Thread(target=supervise, daemon=True).start()
        if test_report:
            check()

    webview.start(background, gui="edgechromium", private_mode=True)
    if failure:
        raise RuntimeError("".join(failure))


def main(arguments):
    session = None
    try:
        # 强制加载 WinForms，禁止缺少 WebView2 时静默退回不兼容的 IE 引擎。
        import clr
        clr.AddReference("System.Windows.Forms")
        clr.AddReference("System.Drawing")
        if arguments[0] == "--radar-self-test" and len(arguments) == 3:
            run_radar("688172", Path(arguments[2]), test_report=Path(arguments[1]))
        elif arguments[0] == "--radar" and len(arguments) == 5:
            session = Path(arguments[3])
            run_radar(arguments[1], Path(arguments[2]), session, int(arguments[4]))
        else:
            raise ValueError("雷达启动参数不完整")
        return 0
    except Exception as error:
        detail = f"大单雷达无法打开：{error}\n请确认已安装 Microsoft Edge WebView2 Runtime。"
        if session is None and len(arguments) == 5:
            session = Path(arguments[3])
        if session:
            write_json(session / "error.json", {"error": detail, "traceback": traceback.format_exc()})
        elif len(arguments) == 3:
            write_json(Path(arguments[1]), {"success": False, "error": detail, "traceback": traceback.format_exc()})
        return 1
