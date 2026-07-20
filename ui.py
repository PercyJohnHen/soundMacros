import sys
import queue
import threading
import tkinter as tk
from tkinter import ttk, scrolledtext
import pystray
from PIL import Image, ImageDraw

from core import AudioDSP, SettingsManager, ACTION_OPTIONS

log_queue = queue.Queue()

class QueueLogger:
    def write(self, text):
        log_queue.put(text)
    def flush(self):
        pass

sys.stdout = QueueLogger()

class AppGUI(tk.Tk):
    def __init__(self, dsp: AudioDSP, settings: SettingsManager):
        super().__init__()
        self.dsp = dsp
        self.settings = settings
        
        self.title("Gesture Control DSP")
        self.geometry("950x650")
        self.configure(bg="#212121")
        self.protocol("WM_DELETE_WINDOW", self.on_closing)

        style = ttk.Style(self)
        style.theme_use('clam')
        style.configure('TCombobox', fieldbackground='#333333', background='#444444', foreground='white')
        
        self.header = tk.Label(self, text="Real-Time Audio Gesture Control", font=("Segoe UI", 18, "bold"), bg="#212121", fg="#ffffff")
        self.header.pack(pady=10)

        self.controls = tk.Frame(self, bg="#212121")
        self.controls.pack(pady=5)

        tk.Button(self.controls, text="▶ Start Engine", font=("Segoe UI", 11, "bold"), bg="#4CAF50", fg="white", width=14, borderwidth=0, padx=10, pady=5, command=self.dsp.start_stream).grid(row=0, column=0, padx=10)
        tk.Button(self.controls, text="⏹ Stop Engine", font=("Segoe UI", 11, "bold"), bg="#f44336", fg="white", width=14, borderwidth=0, padx=10, pady=5, command=self.dsp.stop_stream).grid(row=0, column=1, padx=10)
        tk.Button(self.controls, text="⚙ Recalibrate", font=("Segoe UI", 11, "bold"), bg="#2196F3", fg="white", width=14, borderwidth=0, padx=10, pady=5, command=self.trigger_calibration).grid(row=0, column=2, padx=10)

        self.main_pane = tk.PanedWindow(self, orient=tk.HORIZONTAL, bg="#212121", sashwidth=4)
        self.main_pane.pack(fill=tk.BOTH, expand=True, padx=20, pady=10)

        self.settings_frame = tk.LabelFrame(self.main_pane, text="Custom Gesture Bindings", bg="#212121", fg="#ffffff", font=("Segoe UI", 11), bd=1)
        self.main_pane.add(self.settings_frame, minsize=520)

        scroll_container = tk.Frame(self.settings_frame, bg="#212121")
        scroll_container.pack(fill=tk.BOTH, expand=True, side=tk.TOP, padx=5, pady=5)

        self.canvas = tk.Canvas(scroll_container, bg="#212121", highlightthickness=0)
        self.scrollbar = ttk.Scrollbar(scroll_container, orient="vertical", command=self.canvas.yview)
        self.scroll_frame = tk.Frame(self.canvas, bg="#212121")
        
        self.scroll_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.scroll_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar.pack(side="right", fill="y")

        self.macro_vars = {}
        self.rebuild_settings_panel()

        add_frame = tk.Frame(self.settings_frame, bg="#2b2b2b", bd=2, relief="sunken")
        add_frame.pack(fill=tk.X, side=tk.BOTTOM, pady=10, padx=5)
        
        self.add_type_var = tk.StringVar(value="Tap")
        ttk.Combobox(add_frame, textvariable=self.add_type_var, values=["Tap", "Snap"], state="readonly", width=6).pack(side=tk.LEFT, padx=10, pady=10)
        
        self.add_count_var = tk.IntVar(value=1)
        tk.Spinbox(add_frame, from_=1, to=10, textvariable=self.add_count_var, width=4, bg="#333", fg="white", buttonbackground="#555").pack(side=tk.LEFT, padx=5)
        
        tk.Button(add_frame, text="➕ Add", font=("Segoe UI", 9, "bold"), bg="#4CAF50", fg="white", borderwidth=0, padx=10, pady=4, command=self.add_gesture).pack(side=tk.LEFT, padx=10)
        tk.Button(add_frame, text="✅ Apply & Save", font=("Segoe UI", 10, "bold"), bg="#2196F3", fg="white", borderwidth=0, padx=15, pady=4, command=self.apply_and_save).pack(side=tk.RIGHT, padx=10)

        log_container = tk.Frame(self.main_pane, bg="#212121")
        self.main_pane.add(log_container, minsize=250)
        
        tk.Label(log_container, text="Live Console Logs", font=("Segoe UI", 10), bg="#212121", fg="#aaaaaa").pack(anchor="w", pady=(0, 5))
        self.log_area = scrolledtext.ScrolledText(log_container, wrap=tk.WORD, font=("Consolas", 9), bg="#121212", fg="#4CAF50", borderwidth=0)
        self.log_area.pack(fill=tk.BOTH, expand=True)

        self.tray_var = tk.BooleanVar(value=self.settings.config["minimize_to_tray"])
        tk.Checkbutton(self, text="Minimize to system tray on close", variable=self.tray_var, command=self.save_tray_setting, bg="#212121", fg="white", selectcolor="#333333", activebackground="#212121", activeforeground="white").pack(anchor="w", padx=20, pady=5)

        self.process_log_queue()
        self.setup_tray_icon()

        print("Initializing Application...")
        if self.dsp.load_profile():
            print("Ready to Start.")

    def rebuild_settings_panel(self):
        for widget in self.scroll_frame.winfo_children():
            widget.destroy()

        tk.Label(self.scroll_frame, text="Gesture", bg="#212121", fg="#aaaaaa", width=12, anchor="w").grid(row=0, column=0, padx=5, pady=5)
        tk.Label(self.scroll_frame, text="Action", bg="#212121", fg="#aaaaaa", width=18, anchor="w").grid(row=0, column=1, padx=5, pady=5)
        tk.Label(self.scroll_frame, text="URL", bg="#212121", fg="#aaaaaa", width=22, anchor="w").grid(row=0, column=2, padx=5, pady=5)
        tk.Label(self.scroll_frame, text="Remove", bg="#212121", fg="#aaaaaa").grid(row=0, column=3, padx=5, pady=5)

        self.macro_vars.clear()
        sorted_keys = sorted(self.settings.config["actions"].keys())

        for i, key in enumerate(sorted_keys, start=1):
            saved_data = self.settings.config["actions"][key]
            display_name = key.replace("_", " ").title() + ("s" if not key.endswith("1") else "")
            
            tk.Label(self.scroll_frame, text=display_name, bg="#212121", fg="white", font=("Segoe UI", 10, "bold"), width=12, anchor="w").grid(row=i, column=0, padx=5, pady=5)
            
            type_var = tk.StringVar(value=saved_data["type"])
            val_var = tk.StringVar(value=saved_data["val"])
            self.macro_vars[key] = {"type": type_var, "val": val_var}

            cb = ttk.Combobox(self.scroll_frame, textvariable=type_var, values=ACTION_OPTIONS, state="readonly", width=17)
            cb.grid(row=i, column=1, padx=5, pady=5)
            
            ent = tk.Entry(self.scroll_frame, textvariable=val_var, bg="#333333", fg="white", insertbackground="white", borderwidth=0, width=22)
            ent.grid(row=i, column=2, padx=5, pady=5)

            tk.Button(self.scroll_frame, text="❌", bg="#212121", fg="#f44336", borderwidth=0, cursor="hand2", command=lambda k=key: self.delete_gesture(k)).grid(row=i, column=3, padx=5, pady=5)

            def update_state(e, entry=ent, tvar=type_var):
                if tvar.get() == "Open URL":
                    entry.config(state="normal")
                else:
                    entry.config(state="disabled")
            
            cb.bind("<<ComboboxSelected>>", update_state)
            update_state(None, ent, type_var)

    def _sync_vars_to_config(self):
        for key, vars_dict in self.macro_vars.items():
            if key in self.settings.config["actions"]:
                self.settings.config["actions"][key] = {
                    "type": vars_dict["type"].get(),
                    "val": vars_dict["val"].get()
                }

    def add_gesture(self):
        self._sync_vars_to_config()
        g_type = self.add_type_var.get().lower()
        g_count = self.add_count_var.get()
        key = f"{g_type}_{g_count}"
        
        if key not in self.settings.config["actions"]:
            self.settings.config["actions"][key] = {"type": "None", "val": ""}
            self.settings.save_settings()
            self.rebuild_settings_panel()
            print(f"Added new gesture binding: {key.replace('_', ' ').title()}")

    def delete_gesture(self, key):
        self._sync_vars_to_config()
        if key in self.settings.config["actions"]:
            del self.settings.config["actions"][key]
            self.settings.save_settings()
            self.rebuild_settings_panel()
            print(f"Deleted gesture binding: {key}")

    def apply_and_save(self):
        self._sync_vars_to_config()
        self.settings.save_settings()
        print("Settings applied and saved! They are active immediately.")

    def save_tray_setting(self):
        self.settings.config["minimize_to_tray"] = self.tray_var.get()
        self.settings.save_settings()

    def trigger_calibration(self):
        threading.Thread(target=self.dsp.run_full_calibration, daemon=True).start()

    def process_log_queue(self):
        while not log_queue.empty():
            msg = log_queue.get()
            self.log_area.insert(tk.END, msg)
            self.log_area.see(tk.END)
        self.after(100, self.process_log_queue)

    def setup_tray_icon(self):
        img = Image.new('RGB', (64, 64), color=(33, 33, 33))
        dc = ImageDraw.Draw(img)
        dc.rectangle((16, 16, 48, 48), fill=(76, 175, 80))
        
        menu = pystray.Menu(
            pystray.MenuItem("Show", self.show_window, default=True),
            pystray.MenuItem("Exit", self.quit_app)
        )
        self.tray_icon = pystray.Icon("GestureControl", img, "Gesture Control DSP", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()

    def on_closing(self):
        if self.tray_var.get():
            self.withdraw()
            print("App minimized to system tray. Right-click the icon in the tray to reopen or exit.")
        else:
            self.quit_app()

    def show_window(self, icon, item):
        self.after(0, self.deiconify)

    def quit_app(self, icon=None, item=None):
        self.dsp.stop_stream()
        if hasattr(self, 'tray_icon'):
            self.tray_icon.stop()
        self.destroy()
        sys.exit(0)