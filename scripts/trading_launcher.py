"""Desktop UI for the local Windows demo supervisor."""
import argparse
import os
import queue
import threading
import webbrowser
from pathlib import Path

from launcher_core import ROOT, SLOTS, Supervisor, read_json, request_stop, recover_orphan, identity_state


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--stop", action="store_true")
    parser.add_argument("--headless", action="store_true", help="Run the managed supervisor without the desktop window")
    args = parser.parse_args()
    if args.stop:
        try:
            request_stop()
        except RuntimeError as exc:
            print(str(exc))
            return 1
        return 0

    if args.headless:
        import signal
        supervisor = Supervisor(notify=lambda phase, detail: print(phase, detail, flush=True))
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: supervisor.stop_event.set())
        try:
            supervisor.start(open_dashboard=False)
        except Exception as exc:
            print(str(exc) if isinstance(exc, RuntimeError) else "Startup failed; inspect launcher logs", flush=True)
            return 1
        return 0

    import tkinter as tk
    from tkinter import ttk, messagebox, filedialog
    home = ROOT / "backend" / "data" / "launcher"
    os.environ["STUDIO_STATE_DIR"] = str(ROOT / "backend" / "data" / "demo")
    root = tk.Tk()
    root.title("Trading Studio")
    root.geometry("760x560")
    root.minsize(620, 460)
    root.configure(bg="#101722")
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure(".", background="#101722", foreground="#e3eaf4", fieldbackground="#182332")
    style.configure("Treeview", background="#182332", foreground="#e3eaf4", fieldbackground="#182332", rowheight=32)
    style.configure("Treeview.Heading", background="#243449", foreground="#e3eaf4")
    style.configure("TButton", padding=7)
    style.configure("Title.TLabel", font=("Segoe UI", 20, "bold"))
    frame = ttk.Frame(root, padding=20); frame.pack(fill="both", expand=True)
    ttk.Label(frame, text="TRADING STUDIO", style="Title.TLabel").pack(anchor="w")
    ttk.Label(frame, text="Windows MT5 Demo Runtime    ·    DEMO ONLY").pack(anchor="w", pady=(0, 14))
    phase = tk.StringVar(value="STOPPED")
    detail = tk.StringVar(value="Ready to start")
    ttk.Label(frame, textvariable=phase, font=("Segoe UI", 11, "bold")).pack(anchor="w")
    ttk.Label(frame, textvariable=detail, wraplength=680).pack(anchor="w", pady=(0, 10))
    table = ttk.Treeview(frame, columns=("service", "state", "updated"), show="headings", height=7)
    for col, title, width in (("service","Service",220),("state","Status",260),("updated","Updated",120)):
        table.heading(col, text=title); table.column(col, width=width)
    table.pack(fill="both", expand=True)
    for name in ("PostgreSQL", "Backend API", "Frontend", *SLOTS):
        table.insert("", "end", iid=name, values=(name, "Offline", "—"))
    bar = ttk.Frame(frame); bar.pack(fill="x", pady=(14, 0))
    events = queue.Queue()
    current = {"sup": None, "thread": None, "closing": False, "managed": False}

    def background(fn):
        threading.Thread(target=fn, daemon=True).start()

    def start(allow_switch=False):
        t = current["thread"]
        if t and t.is_alive():return
        data = read_json(home / "runtime.json", {})
        if data and identity_state(data.get("supervisor", {})) == "alive":
            phase.set("MANAGED"); detail.set("Studio is already running. Open Dashboard to view it.")
            return
        sup = Supervisor(notify=lambda s, d: events.put(("phase", s, d)))
        current["sup"] = sup
        def run():
            try:
                sup.start(allow_switch)
            except Exception as exc:
                msg = str(exc) if isinstance(exc, RuntimeError) else "Startup failed; check launcher logs"
                events.put(("error", msg))
            finally:
                events.put(("ended",))
        t = threading.Thread(target=run, daemon=True); current["thread"] = t; t.start()

    def stop():
        if not messagebox.askyesno("Stop Studio", "Pause all demo controls and stop managed services? Open MT5 positions remain open. PostgreSQL and MT5 terminals stay running."):
            return
        sup = current["sup"]
        if sup and current["thread"] and current["thread"].is_alive():
            sup.stop_event.set()
            return
        def request():
            try:
                data = read_json(home / "runtime.json", {})
                if not data:raise RuntimeError("No managed session")
                if identity_state(data.get("supervisor", {})) == "alive":request_stop()
                else:recover_orphan()
                events.put(("phase", "STOPPED", "Stop requested or recovery completed"))
            except Exception as exc:
                events.put(("error", str(exc) if isinstance(exc, RuntimeError) else "Recovery failed; inspect logs"))
        background(request)

    def logs():
        folder = home / "logs"; folder.mkdir(parents=True, exist_ok=True)
        os.startfile(str(folder))

    def dashboard():
        webbrowser.open("http://localhost:3100")

    def register_terminal():
        from app.account_manager import AccountStore
        filename=filedialog.askopenfilename(parent=root,title="Register a local portable MT5 terminal",
                                            filetypes=[("MT5 terminal","terminal64.exe")])
        if not filename:return
        try:
            AccountStore(ROOT/"backend"/"data"/"demo").register_terminal(filename)
            messagebox.showinfo("MT5 terminal","Terminal registered. Add its demo account in the dashboard.")
        except (OSError,ValueError,RuntimeError):
            messagebox.showerror("MT5 terminal","Registration failed. Start Studio first and select a local terminal64.exe.")

    for text, fn in (("Start Studio", start), ("Open Dashboard", dashboard), ("Refresh Status", lambda: refresh()),
                     ("Register MT5", register_terminal), ("View Logs", logs), ("Stop Studio", stop)):
        ttk.Button(bar, text=text, command=fn).pack(side="left", padx=2)

    def refresh():
        data = read_json(home / "runtime.json", {})
        roles = data.get("roles", {})
        stamp = __import__("datetime").datetime.now().strftime("%H:%M:%S")
        phase_name = data.get("phase", "STOPPED")
        db = "Ready" if phase_name in ("STARTING_API","STARTING_WEB","STARTING_WORKERS","READY","DEGRADED") else "Offline"
        table.item("PostgreSQL", values=("PostgreSQL", db, stamp))
        for name, role in (("Backend API","api"),("Frontend","web")):
            state = identity_state(roles[role]) if role in roles else "offline"
            table.item(name, values=(name, "Running" if state == "alive" else state.title(), stamp))
        from app import demo_state
        for slot in SLOTS:
            v = demo_state.status(slot)
            label = v["state"].replace("_", " ").title()
            if v.get("connected") and not v.get("tick_fresh"):label = "Connected · Stale feed"
            table.item(slot, values=(slot, label, stamp))

    def tick():
        try:
            while True:
                event = events.get_nowait()
                if event[0] == "phase":
                    phase.set(event[1]); detail.set(event[2] or event[1].replace("_", " ").title())
                elif event[0] == "error":
                    phase.set("BLOCKED"); detail.set(event[1])
                    if event[1] == "RESEARCH_CONFLICT":
                        if messagebox.askyesno("Switch runtime", "Docker Research API/web are running. Stop only Trading's Docker API/web and switch to Windows Demo?"):
                            root.after(300, lambda: start(True))
                elif event[0] == "ended" and current["closing"]:
                    root.destroy(); return
        except queue.Empty:
            pass
        try:refresh()
        except (OSError, ValueError):pass
        root.after(1500, tick)

    def close():
        t = current["thread"]
        if t and t.is_alive():
            answer = messagebox.askyesnocancel("Trading Studio", "Yes: minimize and keep running.\nNo: stop Studio and exit.\nCancel: stay open.")
            if answer is True:root.iconify()
            elif answer is False:
                current["closing"] = True
                current["sup"].stop_event.set()
        else:root.destroy()

    root.protocol("WM_DELETE_WINDOW", close)
    root.after(100, tick)
    root.after(200, start)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
