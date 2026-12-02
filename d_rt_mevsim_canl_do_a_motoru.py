import sys
import os
import math
import time
import json
import base64
import socket
import winreg
import random
import ctypes
import ctypes.wintypes as wt
import tempfile
import threading
import subprocess
import traceback
from datetime import datetime

# ============================================================================
# SIFIR DOSYA MİMARİSİ SABİTLERİ (MASAÜSTÜNDE HİÇBİR DOSYA OLUŞTURULMAZ)
# ============================================================================
APP_DIR = os.path.dirname(os.path.abspath(__file__))
REG_PATH = r"Software\DortMevsimCanliDoga"
MUTEX_NAME = "Local\\DortMevsimCanliDoga_SingleInstance_v5"
IPC_HOST = "127.0.0.1"
IPC_PORT = 49873

# 64-bit Windows güvenli Win32 API tanımları (HWND/HANDLE taşma ve çökme önleyici)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_dwm = ctypes.WinDLL("dwmapi", use_last_error=True)

_k32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
_k32.CreateMutexW.restype = wt.HANDLE
_k32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
_k32.OpenMutexW.restype = wt.HANDLE
_k32.CloseHandle.argtypes = [wt.HANDLE]
_k32.CloseHandle.restype = wt.BOOL

_u32.GetForegroundWindow.argtypes = []
_u32.GetForegroundWindow.restype = wt.HWND
_u32.GetClassNameW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
_u32.GetClassNameW.restype = ctypes.c_int
_u32.GetWindowRect.argtypes = [wt.HWND, ctypes.POINTER(wt.RECT)]
_u32.GetWindowRect.restype = wt.BOOL
_u32.IsWindow.argtypes = [wt.HWND]
_u32.IsWindow.restype = wt.BOOL
_u32.IsWindowVisible.argtypes = [wt.HWND]
_u32.IsWindowVisible.restype = wt.BOOL
_u32.IsIconic.argtypes = [wt.HWND]
_u32.IsIconic.restype = wt.BOOL
_u32.IsZoomed.argtypes = [wt.HWND]
_u32.IsZoomed.restype = wt.BOOL
_u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
_u32.GetAsyncKeyState.restype = ctypes.c_short
_u32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
_u32.SystemParametersInfoW.restype = wt.BOOL
_u32.MessageBoxW.argtypes = [wt.HWND, wt.LPCWSTR, wt.LPCWSTR, wt.UINT]
_u32.MessageBoxW.restype = ctypes.c_int
_u32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
_u32.GetWindowThreadProcessId.restype = wt.DWORD

_get_win_long = getattr(_u32, "GetWindowLongPtrW", _u32.GetWindowLongW)
_set_win_long = getattr(_u32, "SetWindowLongPtrW", _u32.SetWindowLongW)
_get_win_long.argtypes = [wt.HWND, ctypes.c_int]
_get_win_long.restype = ctypes.c_ssize_t
_set_win_long.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_ssize_t]
_set_win_long.restype = ctypes.c_ssize_t

WNDENUMPROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
_u32.EnumWindows.argtypes = [WNDENUMPROC, wt.LPARAM]
_u32.EnumWindows.restype = wt.BOOL

_dwm.DwmGetWindowAttribute.argtypes = [wt.HWND, wt.DWORD, ctypes.c_void_p, wt.DWORD]
_dwm.DwmGetWindowAttribute.restype = ctypes.c_long


def cleanup_legacy_desktop_files():
    """Eski sürümlerden masaüstünde kalmış olabilecek tüm geçici dosyaları temizler."""
    legacy_names = (
        "mevsim_calisiyor.pid",
        "mevsim_komut.txt",
        "mevsim_ayarlar.json",
        "mevsim_hata.txt",
        "canli_arkaplan_a.bmp",
        "canli_arkaplan_b.bmp",
        "kilit_ekrani_a.png",
        "kilit_ekrani_b.png",
    )
    for fname in legacy_names:
        fpath = os.path.join(APP_DIR, fname)
        if os.path.exists(fpath):
            try:
                os.remove(fpath)
            except OSError:
                pass


def is_instance_running() -> bool:
    """Win32 Named Mutex ile arka planda çalışan örnek olup olmadığını dosya oluşturmadan denetler."""
    SYNCHRONIZE = 0x00100000
    h_mutex = _k32.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
    if h_mutex:
        _k32.CloseHandle(h_mutex)
        return True
    return False


def send_ipc_command(cmd_text: str) -> bool:
    """Bellek içi localhost UDP soketi üzerinden çalışan motora komut iletir."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.settimeout(0.35)
            sock.sendto(cmd_text.encode("utf-8"), (IPC_HOST, IPC_PORT))
        return True
    except OSError:
        return False


def stop_running_instance():
    """Çalışan örneğe bellek içi QUIT sinyali gönderir."""
    send_ipc_command("QUIT")
    for _ in range(25):
        if not is_instance_running():
            break
        time.sleep(0.1)


def save_registry_config(data: dict):
    """Kullanıcı ayarlarını dosya oluşturmadan Windows Kayıt Defteri (HKCU) içine kaydeder."""
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REG_PATH) as key:
            winreg.SetValueEx(key, "ConfigJson", 0, winreg.REG_SZ, json.dumps(data, ensure_ascii=False))
    except OSError:
        pass


def load_registry_config() -> dict:
    """Windows Kayıt Defteri içerisinden kullanıcı ayarlarını okur."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REG_PATH, 0, winreg.KEY_READ) as key:
            raw, _ = winreg.QueryValueEx(key, "ConfigJson")
            return json.loads(raw)
    except Exception:
        return {}


def get_current_windows_wallpaper_path() -> str:
    """Kullanıcının mevcut Windows masaüstü arka plan görselinin yolunu okur."""
    try:
        buf = ctypes.create_unicode_buffer(520)
        SPI_GETDESKWALLPAPER = 0x0073
        if _u32.SystemParametersInfoW(SPI_GETDESKWALLPAPER, 520, buf, 0):
            path = buf.value.strip()
            if path and os.path.exists(path):
                return path
    except Exception:
        pass
    return ""


def launch_detached_gui():
    """Arka plan grafik motorunu Microsoft Store Python (WindowsApps) dahil tüm ortamlarda güvenli başlatır."""
    CREATE_NEW_PROCESS_GROUP = 0x00000200
    CREATE_NO_WINDOW = 0x08000000
    flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
    return subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "--gui"],
        cwd=APP_DIR,
        creationflags=flags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def run_launcher():
    """Komut satırı / çift tıklama başlatıcısı."""
    os.system("chcp 65001 >nul")
    cleanup_legacy_desktop_files()

    if is_instance_running():
        print("========================================================")
        print("  DÖRT MEVSİM CANLI DOĞA MOTORU (ARKA PLANDA AKTİF)")
        print("========================================================")
        print("  [1] Uygulamayı Kapat (Durdur)")
        print("  [2] Kontrol Panelini Ekrana Getir")
        print("  [3] Canlı Kilit Ekranını Başlat (Hareketli)")
        print("  [4] Kar Küreme Araçlarını Çağır")
        print("  [5] Uygulamayı Yeniden Başlat")
        print("  [0] İptal (Açık Kalsın)")
        print("========================================================")
        choice = input("Seçiminiz (Kapatmak için Enter veya 1): ").strip()
        if choice in ("", "1"):
            print("\nUygulama kapatılıyor...")
            stop_running_instance()
            print("Uygulama başarıyla kapatıldı.")
            time.sleep(0.8)
            return
        elif choice == "2":
            send_ipc_command("SHOW_PANEL")
            return
        elif choice == "3":
            send_ipc_command("LIVE_LOCKSCREEN")
            return
        elif choice == "4":
            send_ipc_command("SUMMON_PLOWS")
            return
        elif choice == "5":
            stop_running_instance()
        else:
            return

    try:
        import PyQt6  # noqa: F401
    except ImportError:
        print("PyQt6 kütüphanesi kuruluyor, lütfen bekleyin...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "PyQt6"])

    print("Dört Mevsim Canlı Doğa başlatılıyor...")
    proc = launch_detached_gui()

    for _ in range(40):
        time.sleep(0.1)
        if is_instance_running():
            print("\n[BAŞARILI] Uygulama ve Kontrol Merkezi açıldı!")
            time.sleep(0.9)
            return
        if proc is not None and proc.poll() is not None:
            break

    print("\nArka plan başlatma doğrulanamadı, doğrudan başlatılıyor...")
    run_gui()


# ============================================================================
# ANA GRAFİK, PENCERE FİZİĞİ VE DOĞA SİMÜLASYON MOTORU
# ============================================================================
def run_gui():
    cleanup_legacy_desktop_files()

    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")

    ctypes.set_last_error(0)
    mutex_handle = _k32.CreateMutexW(None, True, MUTEX_NAME)
    if ctypes.get_last_error() == 183:
        send_ipc_command("SHOW_PANEL")
        if mutex_handle:
            _k32.CloseHandle(mutex_handle)
        return

    # PyQt6 slot içi beklenmedik hataların uygulamayı sessizce kapatmasını önler
    def _safe_excepthook(exc_type, exc_value, exc_tb):
        if sys.stderr is not None:
            traceback.print_exception(exc_type, exc_value, exc_tb)

    sys.excepthook = _safe_excepthook

    try:
        from PyQt6.QtCore import Qt, QTimer, QPointF, QRectF, QRect, QBuffer, QIODevice, pyqtSignal, QObject
        from PyQt6.QtGui import (
            QPainter,
            QColor,
            QPen,
            QBrush,
            QLinearGradient,
            QRadialGradient,
            QPainterPath,
            QPixmap,
            QImage,
            QIcon,
            QCursor,
            QPolygonF,
            QRegion,
            QAction,
            QFont,
        )
        from PyQt6.QtWidgets import (
            QApplication,
            QWidget,
            QSystemTrayIcon,
            QMenu,
            QVBoxLayout,
            QHBoxLayout,
            QGridLayout,
            QLabel,
            QPushButton,
            QSlider,
            QComboBox,
            QCheckBox,
            QGroupBox,
        )

        # --------------------------------------------------------------------
        # MATEMATİK, RENK VE KADEME YARDIMCILARI
        # --------------------------------------------------------------------
        def clamp(v: float, lo: float, hi: float) -> float:
            return lo if v < lo else (hi if v > hi else v)

        def lerp(a: float, b: float, t: float) -> float:
            t = clamp(t, 0.0, 1.0)
            return a + (b - a) * t

        def smoothstep(e0: float, e1: float, x: float) -> float:
            if e1 == e0:
                return 0.0
            t = clamp((x - e0) / (e1 - e0), 0.0, 1.0)
            return t * t * (3.0 - 2.0 * t)

        def rgba(r: float, g: float, b: float, a: float = 255.0) -> QColor:
            return QColor(
                int(clamp(r, 0, 255)),
                int(clamp(g, 0, 255)),
                int(clamp(b, 0, 255)),
                int(clamp(a, 0, 255)),
            )

        def mix_rgb(c1: tuple, c2: tuple, t: float) -> tuple:
            t = clamp(t, 0.0, 1.0)
            return (
                c1[0] + (c2[0] - c1[0]) * t,
                c1[1] + (c2[1] - c1[1]) * t,
                c1[2] + (c2[2] - c1[2]) * t,
            )

        def snow_density_tier_label(val: int) -> str:
            if val <= 0:
                return "Kapalı"
            elif val <= 110:
                return "Hafif"
            elif val <= 240:
                return "Orta"
            elif val <= 375:
                return "Yoğun"
            return "Tipi"

        def wind_speed_tier_label(val: float) -> str:
            av = abs(val)
            if av <= 12:
                return "Durgun"
            elif av <= 48:
                return "Hafif"
            elif av <= 95:
                return "Orta"
            elif av <= 140:
                return "Sert"
            return "Fırtına"

        def wind_gust_tier_label(val: float) -> str:
            if val <= 12:
                return "Sabit"
            elif val <= 38:
                return "Hafif"
            elif val <= 72:
                return "Dalgalı"
            return "Bora"

        SEASON_NAMES = ["Kış", "İlkbahar", "Yaz", "Sonbahar"]
        STAGE_NAMES = ["Tohum", "Çim", "Fidan", "Genç ağaç", "Ağaç", "Yaşlı ağaç"]

        AUTUMN_PALETTE = [
            (245, 192, 42),
            (240, 120, 34),
            (208, 46, 42),
            (162, 68, 36),
        ]
        SPRING_BLOSSOMS = [
            (255, 184, 204),
            (255, 212, 226),
            (255, 244, 248),
            (252, 158, 188),
        ]
        SUMMER_GREENS = [
            (44, 114, 72),
            (62, 146, 90),
            (84, 176, 108),
            (114, 198, 124),
        ]
        FLOWER_COLORS = [
            (255, 248, 220),
            (255, 138, 172),
            (255, 206, 58),
            (182, 132, 245),
        ]

        # 11 dilimli rüzgâr esnemesi için ön-hesaplanmış u^2 tablosu (yüksek performans)
        SLICE_COUNT = 11
        SLICE_U2 = [(i / SLICE_COUNT) ** 2 for i in range(SLICE_COUNT + 1)]

        # --------------------------------------------------------------------
        # WIN32 MASAÜSTÜ GÖRÜNÜRLÜK VE DOSYA PENCERESİ İZLEYİCİ
        # --------------------------------------------------------------------
        user32 = _u32
        dwmapi = _dwm

        class Win32DesktopTracker:
            """
            1) Kullanıcının masaüstünde (veya masaüstündeki dosya pencerelerinde) olup olmadığını algılar.
               Başka uygulama / tarayıcı / tam ekran pencereye geçildiğinde animasyonu gizler ve CPU'yu boşaltır.
            2) Yalnızca gerçek, görünür, tam ekran olmayan dosya pencerelerinin fiziksel koordinatlarını
               kendi katman penceresinin orijinine göre piksel hassasiyetinde dönüştürür (havada yüzen çizgi hatası yok!).
            """

            DWMWA_EXTENDED_FRAME_BOUNDS = 9
            DWMWA_CLOAKED = 14
            GWL_EXSTYLE = -20
            WS_EX_TOOLWINDOW = 0x00000080
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000

            DESKTOP_CLASSES = {
                "Progman",
                "WorkerW",
                "Shell_TrayWnd",
                "Shell_SecondaryTrayWnd",
                "NotifyIconOverflowWindow",
                "TaskListThumbnailWnd",
            }
            FILE_WINDOW_CLASSES = {"CabinetWClass", "ExploreWClass"}

            def __init__(self):
                self._cached_hwnds: list[int] = []
                self._last_enum_t = 0.0

            def get_class_name(self, hwnd: int) -> str:
                if not hwnd:
                    return ""
                try:
                    buf = ctypes.create_unicode_buffer(64)
                    if user32.GetClassNameW(hwnd, buf, 64) > 0:
                        return buf.value
                except Exception:
                    pass
                return ""

            def get_frame_rect(self, hwnd: int) -> tuple[int, int, int, int] | None:
                if not hwnd:
                    return None
                try:
                    rect = wt.RECT()
                    hr = dwmapi.DwmGetWindowAttribute(
                        hwnd,
                        self.DWMWA_EXTENDED_FRAME_BOUNDS,
                        ctypes.byref(rect),
                        ctypes.sizeof(rect),
                    )
                    if hr != 0 or rect.right <= rect.left or rect.bottom <= rect.top:
                        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                            return None
                    return (rect.left, rect.top, rect.right, rect.bottom)
                except Exception:
                    return None

            def is_cloaked(self, hwnd: int) -> bool:
                if not hwnd:
                    return False
                try:
                    cloaked = wt.DWORD(0)
                    hr = dwmapi.DwmGetWindowAttribute(
                        hwnd,
                        self.DWMWA_CLOAKED,
                        ctypes.byref(cloaked),
                        ctypes.sizeof(cloaked),
                    )
                    return hr == 0 and cloaked.value != 0
                except Exception:
                    return False

            def is_desktop_active(self, own_hwnds: set[int], screen_phys_w: int, screen_phys_h: int) -> bool:
                """Yalnızca masaüstündeyken (veya masaüstü üstündeki küçük dosya pencerelerindeyken) True döner."""
                try:
                    fg_raw = user32.GetForegroundWindow()
                    fg = int(fg_raw) if fg_raw else 0
                    if fg == 0 or fg in own_hwnds:
                        return True

                    # Kendi uygulamamıza ait tüm pencereler (açılır listeler, tepsi menüsü, kontrol paneli) aktif kalsın
                    fg_pid = wt.DWORD(0)
                    user32.GetWindowThreadProcessId(fg, ctypes.byref(fg_pid))
                    if fg_pid.value == os.getpid():
                        return True

                    cls_name = self.get_class_name(fg)
                    if cls_name in self.DESKTOP_CLASSES:
                        return True

                    # Ön plandaki pencere tam ekran veya ekranı kaplamışsa (tarayıcı, uygulama vb.) masaüstünde değiliz!
                    if user32.IsZoomed(fg):
                        return False

                    r = self.get_frame_rect(fg)
                    if r is not None:
                        pw = r[2] - r[0]
                        ph = r[3] - r[1]
                        if pw >= screen_phys_w - 24 and ph >= screen_phys_h - 80:
                            return False

                    # Masaüstü üzerindeki normal (küçültülmemiş, tam ekran olmayan) dosya pencerelerine izin ver
                    if cls_name in self.FILE_WINDOW_CLASSES:
                        return True

                    return False
                except Exception:
                    return True

            def scan_file_windows(
                self,
                now_t: float,
                overlay_hwnd: int,
                dpr: float,
                screen_phys_w: int,
                screen_phys_h: int,
                exclude_hwnds: set[int],
            ) -> list[dict]:
                ov_rect = self.get_frame_rect(overlay_hwnd)
                ox, oy = (ov_rect[0], ov_rect[1]) if ov_rect is not None else (0, 0)

                if now_t - self._last_enum_t >= 0.16 or not self._cached_hwnds:
                    self._last_enum_t = now_t
                    found: list[int] = []

                    def _cb(hwnd, _lparam):
                        try:
                            if not hwnd:
                                return True
                            ih = int(hwnd)
                            if ih in exclude_hwnds:
                                return True
                            win_pid = wt.DWORD(0)
                            user32.GetWindowThreadProcessId(ih, ctypes.byref(win_pid))
                            if win_pid.value == os.getpid():
                                return True
                            if not user32.IsWindowVisible(ih) or user32.IsIconic(ih) or user32.IsZoomed(ih):
                                return True
                            if self.is_cloaked(ih):
                                return True

                            ex_style = int(_get_win_long(ih, self.GWL_EXSTYLE))
                            if ex_style & (self.WS_EX_TOOLWINDOW | self.WS_EX_TRANSPARENT | self.WS_EX_NOACTIVATE):
                                return True

                            cls_name = self.get_class_name(ih)
                            if cls_name in self.DESKTOP_CLASSES:
                                return True

                            found.append(ih)
                        except Exception:
                            pass
                        return True

                    try:
                        cb_ref = WNDENUMPROC(_cb)
                        user32.EnumWindows(cb_ref, 0)
                    except Exception:
                        pass
                    self._cached_hwnds = found

                results: list[dict] = []
                inv_dpr = 1.0 / max(1.0, dpr)
                for z_idx, hwnd in enumerate(self._cached_hwnds):
                    try:
                        if (
                            hwnd in exclude_hwnds
                            or not user32.IsWindow(hwnd)
                            or not user32.IsWindowVisible(hwnd)
                            or user32.IsIconic(hwnd)
                            or user32.IsZoomed(hwnd)
                        ):
                            continue
                        r = self.get_frame_rect(hwnd)
                        if r is None:
                            continue
                        pl, pt, pr, pb = r
                        pw = pr - pl
                        ph = pb - pt
                        if pw < 160 or ph < 80:
                            continue
                        if pw >= screen_phys_w - 16 and ph < 110:
                            continue
                        if pr <= ox + 20 or pl >= ox + screen_phys_w - 20 or pb <= oy + 20 or pt >= oy + screen_phys_h - 30:
                            continue

                        lx = (pl - ox) * inv_dpr
                        ly = (pt - oy) * inv_dpr
                        lw = pw * inv_dpr
                        lh = ph * inv_dpr
                        results.append(
                            {
                                "hwnd": hwnd,
                                "z": z_idx,
                                "x": lx,
                                "y": ly,
                                "w": lw,
                                "h": lh,
                                "right": lx + lw,
                                "bottom": ly + lh,
                            }
                        )
                    except Exception:
                        continue
                return results

        # --------------------------------------------------------------------
        # ARKA PLAN VE KİLİT EKRANI İŞÇİSİ (SIFIR DOSYA & BELLEK İÇİ AKIŞ)
        # --------------------------------------------------------------------
        class StatusBridge(QObject):
            message_ready = pyqtSignal(str)

        class BackdropWorker:
            """Windows duvar kağıdını ve kilit ekranını günceller; masaüstünde kalıcı dosya bırakmaz."""

            def __init__(self, bridge: StatusBridge):
                self.bridge = bridge
                self._busy = False

            def is_busy(self) -> bool:
                return self._busy

            def apply_image_file_async(self, image_path: str, do_wallpaper: bool, do_lockscreen: bool, silent: bool = False):
                if self._busy or not image_path or not os.path.exists(image_path):
                    return
                self._busy = True

                def task():
                    msgs = []
                    tmp_bmp_path = None
                    try:
                        if do_wallpaper:
                            target_wp = image_path
                            if not image_path.lower().endswith(".bmp"):
                                qimg = QImage(image_path)
                                if not qimg.isNull():
                                    fd, tmp_bmp_path = tempfile.mkstemp(prefix="~dm_wp_", suffix=".bmp")
                                    os.close(fd)
                                    qimg.save(tmp_bmp_path, "BMP")
                                    target_wp = tmp_bmp_path
                            ok_wp = bool(user32.SystemParametersInfoW(20, 0, ctypes.create_unicode_buffer(target_wp), 3))
                            time.sleep(0.08)
                            if tmp_bmp_path and os.path.exists(tmp_bmp_path):
                                try:
                                    os.remove(tmp_bmp_path)
                                except OSError:
                                    pass
                                tmp_bmp_path = None
                            if ok_wp:
                                msgs.append("Seçilen görsel temel arka plan ve masaüstü resmi yapıldı")
                            else:
                                msgs.append("Temel arka plan güncellendi; Windows duvar kağıdı uygulanamadı")

                        if do_lockscreen:
                            qimg = QImage(image_path)
                            if not qimg.isNull():
                                ba = QBuffer()
                                ba.open(QIODevice.OpenModeFlag.WriteOnly)
                                qimg.save(ba, "PNG")
                                png_bytes = bytes(ba.data())
                                ba.close()
                                b64_payload = base64.b64encode(png_bytes).decode("ascii")
                                self._apply_lockscreen_b64(b64_payload, msgs)
                    except Exception as exc:
                        msgs.append(f"Arka plan uyarısı: {exc}")
                    finally:
                        if tmp_bmp_path and os.path.exists(tmp_bmp_path):
                            try:
                                os.remove(tmp_bmp_path)
                            except OSError:
                                pass
                        self._busy = False
                        if msgs and not silent:
                            self.bridge.message_ready.emit(" | ".join(msgs))

                threading.Thread(target=task, daemon=True).start()

            def apply_async(self, qimage: QImage, do_wallpaper: bool, do_lockscreen: bool, silent: bool = False):
                if self._busy:
                    return
                self._busy = True
                img_copy = qimage.copy()

                def task():
                    msgs = []
                    tmp_wp_path = None
                    try:
                        if do_wallpaper:
                            fd, tmp_wp_path = tempfile.mkstemp(prefix="~dm_bg_", suffix=".bmp")
                            os.close(fd)
                            img_copy.save(tmp_wp_path, "BMP")
                            user32.SystemParametersInfoW(20, 0, ctypes.create_unicode_buffer(tmp_wp_path), 3)
                            time.sleep(0.08)
                            try:
                                os.remove(tmp_wp_path)
                            except OSError:
                                pass
                            msgs.append("Masaüstü arka planı güncellendi")

                        if do_lockscreen:
                            ba = QBuffer()
                            ba.open(QIODevice.OpenModeFlag.WriteOnly)
                            img_copy.save(ba, "PNG")
                            png_bytes = bytes(ba.data())
                            ba.close()
                            b64_payload = base64.b64encode(png_bytes).decode("ascii")
                            self._apply_lockscreen_b64(b64_payload, msgs)
                    except Exception as exc:
                        msgs.append(f"Arka plan uyarısı: {exc}")
                    finally:
                        if tmp_wp_path and os.path.exists(tmp_wp_path):
                            try:
                                os.remove(tmp_wp_path)
                            except OSError:
                                pass
                        self._busy = False
                        if msgs and not silent:
                            self.bridge.message_ready.emit(" | ".join(msgs))

                threading.Thread(target=task, daemon=True).start()

            @staticmethod
            def _apply_lockscreen_b64(b64_payload: str, msgs: list[str]):
                ps_script = (
                    "$ErrorActionPreference='Stop';"
                    "$b64=[Console]::In.ReadToEnd();"
                    "$bytes=[Convert]::FromBase64String($b64);"
                    "$cdm='HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\ContentDeliveryManager';"
                    "if(Test-Path $cdm){"
                    "Set-ItemProperty -Path $cdm -Name 'RotatingLockScreenEnabled' -Value 0 -ErrorAction SilentlyContinue;"
                    "Set-ItemProperty -Path $cdm -Name 'RotatingLockScreenOverlayEnabled' -Value 0 -ErrorAction SilentlyContinue"
                    "};"
                    "[Windows.System.UserProfile.LockScreen,Windows.System.UserProfile,ContentType=WindowsRuntime]|Out-Null;"
                    "[Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]|Out-Null;"
                    "[Windows.Storage.Streams.DataWriter,Windows.Storage.Streams,ContentType=WindowsRuntime]|Out-Null;"
                    "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
                    "$ms=[System.WindowsRuntimeSystemExtensions].GetMethods();"
                    "$mAct=($ms|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction'})[0];"
                    "$mOpU=($ms|Where-Object{$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'})[0];"
                    "$stream=New-Object Windows.Storage.Streams.InMemoryRandomAccessStream;"
                    "$writer=New-Object Windows.Storage.Streams.DataWriter($stream);"
                    "$writer.WriteBytes($bytes);"
                    "$tStore=$mOpU.MakeGenericMethod([uint32]).Invoke($null,@($writer.StoreAsync()));"
                    "$tStore.Wait(-1)|Out-Null;"
                    "$stream.Seek(0);"
                    "$tSet=$mAct.Invoke($null,@([Windows.System.UserProfile.LockScreen]::SetImageStreamAsync($stream)));"
                    "$tSet.Wait(-1)|Out-Null;"
                    "$writer.Dispose();$stream.Dispose();"
                )
                res = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps_script],
                    input=b64_payload,
                    capture_output=True,
                    text=True,
                    creationflags=0x08000000,
                )
                if res.returncode == 0:
                    msgs.append(
                        "Windows kilit görseli güncellendi (Not: Win+L statiktir; hareketli kilit ekranı için 'Canlı Kilit Ekranını Başlat'ı kullanın)"
                    )
                else:
                    msgs.append("Windows kilit ekranı izin kısıtı; 'Canlı Kilit Ekranını Başlat' modunu kullanabilirsiniz")

        # --------------------------------------------------------------------
        # VERİ MODELLERİ: PENCERE KARI, KARTOPU/KARDAN FİGÜR YIĞINI, KAR KÜREME ARACI, DOĞA
        # --------------------------------------------------------------------
        class WindowSnowShelf:
            """Dosya penceresi üst kenarındaki doğal dalgalı kar birikintisi ve ivme/yerçekimi durumu."""

            BIN_W = 10

            def __init__(self, info: dict):
                self.hwnd = info["hwnd"]
                self.z = info["z"]
                self.x = info["x"]
                self.y = info["y"]
                self.w = info["w"]
                self.h = info["h"]
                self.vx = 0.0
                self.vy = 0.0
                self.bounce_offset = 0.0
                self.bounce_vel = 0.0
                self.missing_time = 0.0
                n_bins = max(6, int(self.w // self.BIN_W) + 1)
                self.bins = [0.0 for _ in range(n_bins)]
                self.drift_bias = [
                    0.68 + 0.34 * math.sin(i * 0.55 + (hwnd % 17)) + 0.18 * math.cos(i * 1.15)
                    for i in range(n_bins)
                ]

            def resize_bins_if_needed(self, new_w: float):
                n_bins = max(6, int(new_w // self.BIN_W) + 1)
                if n_bins != len(self.bins):
                    old_n = len(self.bins)
                    self.bins = [
                        self.bins[min(old_n - 1, int(i * old_n / n_bins))]
                        for i in range(n_bins)
                    ]
                    self.drift_bias = [
                        0.68 + 0.34 * math.sin(i * 0.55 + (self.hwnd % 17)) + 0.18 * math.cos(i * 1.15)
                        for i in range(n_bins)
                    ]

        class CascadeSnowParticle:
            """Pencere kapanınca dökülen kar perdesi, paramparça olan kartopu veya kar küreme spreyi."""

            def __init__(
                self,
                x: float,
                y: float,
                vx: float,
                vy: float,
                mass: float,
                size: float,
                air_drag: float = 0.85,
                is_sparkle: bool = False,
                life: float = 3.5,
            ):
                self.x = x
                self.y = y
                self.vx = vx
                self.vy = vy
                self.mass = mass
                self.size = size
                self.air_drag = air_drag
                self.is_sparkle = is_sparkle
                self.life = life
                self.max_life = life
                self.flutter_phase = random.uniform(0.0, math.tau)
                self.bounces = 0
                self.alpha = 248.0

        class SnowStack:
            """
            Birleşik Kartopu ve Kardan Figür Yığını:
              - 1 top  : Tek kartopu (mouse tıklamadan sağdan/soldan itilince yuvarlanarak büyür;
                         pencere köşesinden aşağı yuvarlanıp düşebilir; sol tıkla fırlatılabilir!)
              - 2 top  : Üst üste 2 kartopu
              - 3+ top : Rastgele Kardan adam / Kar kadın / Kardan çocuk oluşur (pof efekti ile)!
                         Üzerine yeni kartopu VEYA başka bir kardan figür sol tıkla sürüklenip bırakılabilir.
            """

            SCENARIOS = ("snowman", "snowwoman", "snowchild")

            def __init__(self, x: float, y: float, initial_r: float = 8.0, shelf_hwnd: int = 0):
                self.x = x
                self.y = y  # Taban temas noktası (bottom-center)
                self.vx = 0.0
                self.vy = 0.0
                self.balls: list[float] = [initial_r]
                self.angle = 0.0
                self.shelf_hwnd = shelf_hwnd
                self.airborne = False
                self.fall_start_y = y
                self.peak_y = y
                self.grabbed = False
                self.grab_off_x = 0.0
                self.grab_off_y = 0.0
                self.being_packed = False
                self.ignore_shelf_hwnd = 0
                self.ignore_shelf_timer = 0.0

                # Elastik çarpma ezilme-esnemesi (hero-3 zıplama hissi)
                self.squash_y = 1.0
                self.squash_vel = 0.0

                self.scenario: str | None = None
                self.facing = random.choice((-1, 1))
                self.accent_rgb = random.choice(
                    [
                        (220, 52, 68),
                        (46, 134, 222),
                        (165, 84, 198),
                        (38, 166, 154),
                        (230, 126, 34),
                    ]
                )
                self.secondary_rgb = (250, 214, 92)
                self.health = 1.0
                self.pop_anim = 1.0

            def ball_centers(self) -> list[tuple[float, float, float]]:
                """Alttan üste tüm kartoplarının (cx, cy, r) listesini döndürür."""
                res = []
                scale_m = (0.76 if self.scenario == "snowchild" else 1.0) * self.health
                cur_y = self.y
                for idx, base_r in enumerate(self.balls):
                    r = max(4.0, base_r * scale_m)
                    if idx == 0:
                        cy = cur_y - r * 0.90
                    else:
                        prev_r = res[-1][2]
                        cy = res[-1][1] - prev_r * 0.78 - r * 0.76
                    res.append((self.x, cy, r))
                return res

            def total_height(self) -> float:
                cs = self.ball_centers()
                if not cs:
                    return 0.0
                top_cy, top_r = cs[-1][1], cs[-1][2]
                return max(8.0, self.y - (top_cy - top_r))

            def hit_test(self, mx: float, my: float) -> bool:
                for cx, cy, r in self.ball_centers():
                    if math.hypot(mx - cx, my - cy) <= r + 10.0:
                        return True
                return False

            def ensure_character_if_ready(self, prefer_scenario: str | None = None):
                if len(self.balls) >= 3 and self.scenario is None:
                    self.scenario = prefer_scenario if prefer_scenario in self.SCENARIOS else random.choice(self.SCENARIOS)
                    self.pop_anim = 0.25

        class SnowplowVehicle:
            """
            Masaüstü tabanındaki ve dosya pencere üstlerindeki karları temizleyen animasyonlu Kar Küreme Aracı.
            Sağdan ve soldan gelip bıçağıyla karı küreyerek sürekli sprey halinde savurur ve temizler.
            """

            def __init__(self, x: float, y: float, direction: int, speed: float, shelf_hwnd: int = 0, mini: bool = False):
                self.x = x
                self.y = y
                self.dir = direction  # +1: soldan sağa, -1: sağdan sola
                self.speed = abs(speed)
                self.shelf_hwnd = shelf_hwnd
                self.scale = 0.62 if mini else 1.0
                self.wheel_angle = 0.0
                self.beacon_phase = random.uniform(0.0, math.tau)
                self.bounce_phase = random.uniform(0.0, math.tau)
                self.active = True

        class TreeLeaf:
            def __init__(self, slice_idx: int, side_off: float, max_size: float, birth_order: float, rng: random.Random):
                self.slice_idx = slice_idx
                self.side_off = side_off
                self.max_size = max_size
                self.birth_order = birth_order
                self.blossom_idx = rng.randint(0, len(SPRING_BLOSSOMS) - 1)
                self.green_idx = rng.randint(0, len(SUMMER_GREENS) - 1)
                self.autumn_idx = rng.choices(range(len(AUTUMN_PALETTE)), weights=(26, 34, 28, 12))[0]
                self.base_ang = rng.uniform(-0.75, 0.75)
                self.growth = 0.0
                self.blossom_mix = 0.0
                self.autumn_mix = 0.0
                self.attached = True
                self.wx = 0.0
                self.wy = 0.0
                self.w_ang = 0.0

        class TreeBranch:
            """11 dilimli rüzgâr esnemesi (11-slice bending) destekli optimize edilmiş ağaç dalı."""

            def __init__(self, length: float, rel_angle: float, thickness: float, depth: int, max_depth: int, rng: random.Random):
                self.base_length = length
                self.rel_angle = rel_angle
                self.base_thickness = thickness
                self.depth = depth
                self.max_depth = max_depth
                self.sway_phase = rng.uniform(0.0, math.tau)
                self.snow_load = 0.0
                self.pts: list[tuple[float, float]] = [(0.0, 0.0)] * (SLICE_COUNT + 1)
                self.slice_angles: list[float] = [0.0] * (SLICE_COUNT + 1)
                self.cur_thickness = thickness
                self.visible_scale = 1.0
                self.children: list[TreeBranch] = []
                self.leaves: list[TreeLeaf] = []

                if depth >= max_depth - 1:
                    count = 3 if depth == max_depth - 1 else 4
                    for _ in range(count):
                        b_order = clamp((max_depth - depth) * 0.22 + rng.uniform(0.0, 0.68), 0.0, 0.96)
                        self.leaves.append(
                            TreeLeaf(
                                slice_idx=rng.randint(3, SLICE_COUNT),
                                side_off=rng.uniform(-7.0, 7.0),
                                max_size=rng.uniform(7.5, 11.5),
                                birth_order=b_order,
                                rng=rng,
                            )
                        )

                if depth < max_depth:
                    num_sub = 2 if rng.random() < 0.78 else 3
                    spread = 0.48 if num_sub == 2 else 0.62
                    for i in range(num_sub):
                        frac = (i / (num_sub - 1) - 0.5) * 2.0 if num_sub > 1 else 0.0
                        ang = frac * spread + rng.uniform(-0.14, 0.14)
                        sub_len = length * rng.uniform(0.68, 0.80)
                        sub_thick = max(1.3, thickness * 0.66)
                        self.children.append(TreeBranch(sub_len, ang, sub_thick, depth + 1, max_depth, rng))

        class LifecyclePlant:
            """6 Evreli Doğa Döngüsü: Tohum → Çim → Fidan → Genç ağaç → Ağaç → Yaşlı ağaç."""

            def __init__(
                self,
                x: float,
                ground_y: float,
                viable: bool,
                screen_h: float,
                seed_id: int | None = None,
                is_anchor: bool = False,
                planted_season: str = "spring",
            ):
                self.x = x
                self.ground_y = ground_y
                self.viable = viable
                self.is_anchor = is_anchor
                # "spring": İlkbahar çiçekli fidan/ağaç, "autumn": Sonbahar renkli fidan/ağaç
                self.planted_season = planted_season
                self.seed_rng = random.Random(seed_id if seed_id is not None else random.randint(1000, 999999))
                self.decay_limit = random.uniform(16.0, 26.0)
                self.decay_elapsed = 0.0
                self.alpha = 1.0
                self.growth_duration = random.uniform(42.0, 62.0)
                self.progress = 0.92 if is_anchor else (0.25 if viable else 0.0)

                scale = clamp(screen_h / 1080.0, 0.68, 1.32) * self.seed_rng.uniform(0.86, 1.12)
                if is_anchor:
                    scale *= 1.06
                self.max_scale = scale
                lean = self.seed_rng.uniform(-0.07, 0.07)
                self.root = TreeBranch(76.0 * scale, -math.pi * 0.5 + lean, 14.0 * scale, 0, 4, self.seed_rng)
                if viable and self.planted_season == "autumn":
                    for br in self._iter_branches(self.root):
                        for lf in br.leaves:
                            lf.attached = True
                            lf.growth = 1.0
                            lf.blossom_mix = 0.0
                            lf.autumn_mix = 1.0
                self.tuft_blades = [
                    (self.seed_rng.uniform(-9.0, 9.0), self.seed_rng.uniform(10.0, 20.0), self.seed_rng.uniform(0.0, math.tau))
                    for _ in range(6)
                ]

            def _iter_branches(self, br: TreeBranch):
                yield br
                for ch in br.children:
                    yield from self._iter_branches(ch)

            @property
            def stage(self) -> int:
                if not self.viable:
                    return 0
                p = self.progress
                if p < 0.08:
                    return 0
                elif p < 0.20:
                    return 1
                elif p < 0.38:
                    return 2
                elif p < 0.62:
                    return 3
                elif p < 0.85:
                    return 4
                return 5

        class ThrownSeedArc:
            def __init__(
                self,
                x0: float,
                y0: float,
                x1: float,
                y1: float,
                viable: bool,
                manual: bool = False,
                planted_season: str = "spring",
            ):
                self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
                self.viable = viable
                self.manual = manual
                self.planted_season = planted_season
                dist = abs(x1 - x0)
                self.arc_h = max(42.0, dist * 0.44) if not manual else 24.0
                self.duration = clamp(0.55 + dist / 420.0, 0.45, 1.15) if not manual else 0.36
                self.t = 0.0
                self.trail: list[tuple[float, float]] = [(x0, y0)]

            def pos_at(self, u: float) -> tuple[float, float]:
                u = clamp(u, 0.0, 1.0)
                return lerp(self.x0, self.x1, u), lerp(self.y0, self.y1, u) - math.sin(u * math.pi) * self.arc_h

        class SowingFarmer:
            def __init__(self, start_x: float, target_end_x: float, speed: float, shirt_rgb: tuple, hat_rgb: tuple):
                self.x = start_x
                self.end_x = target_end_x
                self.dir = 1 if target_end_x > start_x else -1
                self.speed = abs(speed)
                self.walk_phase = random.uniform(0.0, math.tau)
                self.throw_cooldown = random.uniform(0.9, 1.9)
                self.throw_anim = 0.0
                self.thrown_this_swing = False
                self.shirt_rgb = shirt_rgb
                self.hat_rgb = hat_rgb

        class WindStreak:
            def __init__(self, x: float, y: float, length: float, vx: float, vy: float, life: float):
                self.x, self.y, self.length, self.vx, self.vy = x, y, length, vx, vy
                self.life = self.max_life = life

        class AirParticle:
            def __init__(self):
                self.active = False
                self.kind = "snow"
                self.layer = 1
                self.variant = 0
                self.x = self.y = self.vx = self.vy = self.push_vx = self.push_vy = 0.0
                self.size = 4.0
                self.angle = self.spin = self.phase = 0.0
                self.freq = 1.5
                self.color_idx = 0
                self.alpha = 230.0
                self.life = self.max_life = 10.0

        class MeadowBlade:
            def __init__(self, x_ratio: float, h_max: float, has_flower: bool, flower_rgb: tuple):
                self.x_ratio = x_ratio
                self.h_max = h_max
                self.lean = random.uniform(-0.22, 0.22)
                self.phase = random.uniform(0.0, math.tau)
                self.has_flower = has_flower
                self.flower_rgb = flower_rgb
                self.bloom_order = random.uniform(0.05, 0.85)

        class FallenLeaf:
            def __init__(self, x: float, y_off: float, color_idx: int, size: float, angle: float):
                self.x, self.y_off, self.color_idx, self.size, self.angle = x, y_off, color_idx, size, angle
                self.life = 1.0

        # --------------------------------------------------------------------
        # ANA SİMÜLASYON MOTORU
        # --------------------------------------------------------------------
        class SeasonSimulation:
            BIN_W = 10

            def __init__(self, w: float, h: float, ground_y: float):
                self.w = w
                self.h = h
                self.ground_y = ground_y

                # Kullanıcı ayarları
                self.paused = False
                self.season_mode = "real_time"
                self.manual_target = 0.35
                self.weather_mode = "auto"
                self.snow_density = 220
                self.wind_speed = 28.0
                self.wind_gust = 36.0
                self.mouse_wind = True
                self.show_scenery = True
                self.overlay_visible = True
                self.keep_user_wallpaper = False
                self.custom_wallpaper_path = ""
                self.use_embedded_backdrop = False
                self.auto_wallpaper = False
                self.auto_lockscreen = False
                self.auto_plow_enabled = True

                # Çipler
                self.seed_mode = False
                self.anchor_trees_enabled = False
                self.farmer_sowing_boost = 0.0

                # Canlı durum
                self.season_pos = self._calc_realtime_season_pos()
                self.day_hour = self._calc_realtime_hour()
                self.sun_intensity = 0.35
                self.temperature = 0.0
                self.accelerated = False
                self.elapsed = 0.0
                self.eff_wind = 0.0
                self.gust_factor = 0.36

                # Zemin kar kutuları + organik tepecik/yığın profili (düz tabaka engellenir!)
                num_bins = max(12, int(w // self.BIN_W) + 2)
                self.ground_drift_profile = self._make_drift_profile(num_bins)
                init_snow = 16.0 if self.season_pos < 0.95 else 0.0
                self.snow_bins = [
                    max(0.0, init_snow * self.ground_drift_profile[i]) if init_snow > 0 else 0.0
                    for i in range(num_bins)
                ]

                # Pencere üstü kar rafları ve dökülen kar kütleleri
                self.window_shelves: dict[int, WindowSnowShelf] = {}
                self.sorted_shelves: list[WindowSnowShelf] = []
                self.panel_rect: tuple[float, float, float, float] | None = None
                self.cascade_snow: list[CascadeSnowParticle] = []

                # Birleşik Kartopu & Kardan Figür Yığınları + Kar Küreme Araçları
                self.snow_stacks: list[SnowStack] = []
                self.dragged_stack: SnowStack | None = None
                self.active_pack_stack: SnowStack | None = None
                self._throw_vx = 0.0
                self._throw_vy = 0.0
                self.plows: list[SnowplowVehicle] = []
                self.plow_cooldown = 0.0
                self.pack_fx_phase = 0.0
                self.last_feedback = ""

                # 6 Evreli Doğa Döngüsü
                self.anchor_trees: list[LifecyclePlant] = []
                self.plants: list[LifecyclePlant] = []
                self.seed_arcs: list[ThrownSeedArc] = []
                self.farmers: list[SowingFarmer] = []
                self.farmer_spawn_timer = 1.2
                self.grass_emergence = 0.0

                # Rüzgar çizgileri, optimize çayır (95 bıçak) ve parçacık havuzu (460)
                self.wind_streaks: list[WindStreak] = []
                self.meadow = [
                    MeadowBlade(
                        x_ratio=i / 94.0 + random.uniform(-0.004, 0.004),
                        h_max=random.uniform(9.0, 21.0),
                        has_flower=(random.random() < 0.28),
                        flower_rgb=random.choice(FLOWER_COLORS),
                    )
                    for i in range(95)
                ]
                self.fallen_leaves: list[FallenLeaf] = []
                self.pool = [AirParticle() for _ in range(460)]

                self._rebuild_anchor_trees()
                self._seed_initial_particles()

            def _make_drift_profile(self, n: int) -> list[float]:
                """Doğal, dalgalı ve tepecikli kar yığını profili üretir."""
                return [
                    clamp(
                        0.68
                        + 0.32 * math.sin(i * 0.24 + 0.8)
                        + 0.22 * math.cos(i * 0.61)
                        + 0.12 * math.sin(i * 1.37),
                        0.28,
                        1.42,
                    )
                    for i in range(n)
                ]

            @property
            def auto_plow_threshold_px(self) -> float:
                """Ekran ortasının yarısının yarısı seviyesi: h / 8."""
                return max(68.0, self.h * 0.125)

            @property
            def max_ground_snow_px(self) -> float:
                return max(88.0, self.h * 0.155)

            def _rebuild_anchor_trees(self):
                self.anchor_trees.clear()
                if self.anchor_trees_enabled:
                    p_left = LifecyclePlant(self.w * 0.13, self.ground_y, True, self.h, seed_id=8419, is_anchor=True)
                    p_right = LifecyclePlant(self.w * 0.85, self.ground_y, True, self.h, seed_id=4201, is_anchor=True)
                    self.anchor_trees = [p_left, p_right]
                    for pt in self.anchor_trees:
                        self._sync_plant_leaves_instant(pt)

            def set_anchor_trees(self, enabled: bool):
                self.anchor_trees_enabled = enabled
                self._rebuild_anchor_trees()

            def resize(self, w: float, h: float, ground_y: float):
                old_w = max(1.0, self.w)
                self.w, self.h, self.ground_y = w, h, ground_y
                num_bins = max(12, int(w // self.BIN_W) + 2)
                if len(self.snow_bins) != num_bins:
                    old_n = len(self.snow_bins)
                    self.snow_bins = [
                        self.snow_bins[min(old_n - 1, int(i * old_n / num_bins))]
                        for i in range(num_bins)
                    ]
                    self.ground_drift_profile = self._make_drift_profile(num_bins)
                for pl in self.plants:
                    pl.x = (pl.x / old_w) * w
                    pl.ground_y = ground_y
                for st in self.snow_stacks:
                    if st.shelf_hwnd == 0:
                        st.x = (st.x / old_w) * w
                        st.y = ground_y
                self._rebuild_anchor_trees()

            def _calc_realtime_season_pos(self) -> float:
                now = datetime.now().astimezone()
                m = now.month
                d = now.day - 1 + (now.hour / 24.0)
                days_in_m = [31, 29 if now.year % 4 == 0 else 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
                frac_m = clamp(d / days_in_m[m - 1], 0.0, 0.999)
                shifted = (m % 12) + frac_m
                return (shifted / 3.0) % 4.0

            def _calc_realtime_hour(self) -> float:
                now = datetime.now().astimezone()
                return now.hour + now.minute / 60.0 + now.second / 3600.0

            def _iter_branches(self, br: TreeBranch):
                yield br
                for ch in br.children:
                    yield from self._iter_branches(ch)

            def _sync_plant_leaves_instant(self, plant: LifecyclePlant):
                s = self.season_pos % 4.0
                for br in self._iter_branches(plant.root):
                    br.snow_load = 0.45 if (s < 0.92 and br.depth >= 1) else 0.0
                    for lf in br.leaves:
                        if 0.95 <= s < 3.85:
                            lf.attached = True
                            lf.growth = 1.0 if s >= 1.35 else smoothstep(0.95, 1.35, s)
                            lf.blossom_mix = 1.0 - smoothstep(1.28, 1.72, s) if s < 1.8 else 0.0
                            lf.autumn_mix = smoothstep(3.02, 3.65, s) if s >= 3.0 else 0.0
                        else:
                            lf.attached = False
                            lf.growth = 0.0

            def _seed_initial_particles(self):
                if self.season_pos < 0.98 and self.snow_density > 0:
                    count = min(150, self.snow_density)
                    for i in range(count):
                        self._spawn_ambient_particle(self.pool[i], random_y=True)

            def _get_free_particle(self) -> AirParticle | None:
                cap = 230 if self.accelerated else len(self.pool)
                for i in range(cap):
                    if not self.pool[i].active:
                        return self.pool[i]
                return None

            def get_planting_season_key(self) -> str | None:
                """Yalnızca İlkbahar (1.0..2.0) ve Sonbahar (3.0..4.0) mevsimlerinde tohum tutar."""
                s = self.season_pos % 4.0
                if 1.0 <= s < 2.0:
                    return "spring"
                if 3.0 <= s < 4.0:
                    return "autumn"
                return None

            def is_planting_season_valid(self, x: float) -> tuple[bool, str | None]:
                s_key = self.get_planting_season_key()
                if s_key is None:
                    return (False, None)
                b_idx = int(clamp(x / self.BIN_W, 0, len(self.snow_bins) - 1))
                if self.snow_bins[b_idx] >= 5.0:
                    return (False, None)
                return (True, s_key)

            def trigger_sowing_action(self):
                """Çiftçileri sahneye çağırır ve güncel mevsim (İlkbahar / Sonbahar) kurallarına göre tohum ektirir."""
                self.show_scenery = True
                self.farmer_sowing_boost = 12.0
                self.farmer_spawn_timer = 0.0
                s_key = self.get_planting_season_key()
                cur_idx = int(self.season_pos) % 4
                s_name = SEASON_NAMES[cur_idx]

                # En az 2 çiftçiyi sahneye dahil et
                while len(self.farmers) < 2:
                    from_left = len(self.farmers) % 2 == 0
                    sx = random.uniform(self.w * 0.14, self.w * 0.36) if from_left else random.uniform(self.w * 0.64, self.w * 0.86)
                    ex = self.w + 45.0 if from_left else -45.0
                    shirt = random.choice([(68, 138, 198), (206, 98, 72), (82, 162, 108), (186, 142, 66)])
                    hat = random.choice([(224, 192, 118), (196, 158, 92), (146, 104, 64)])
                    self.farmers.append(SowingFarmer(sx, ex, random.uniform(46.0, 64.0), shirt, hat))

                # Mevcut çiftçilerin hemen tohum atmasını tetikle
                for fm in self.farmers:
                    fm.throw_anim = 1.0
                    fm.thrown_this_swing = False
                    fm.throw_cooldown = random.uniform(1.2, 2.2)
                    land_x = clamp(fm.x + fm.dir * random.uniform(65.0, 145.0), 65.0, self.w - 65.0)
                    viable, p_season = self.is_planting_season_valid(land_x)
                    self.seed_arcs.append(
                        ThrownSeedArc(
                            fm.x + fm.dir * 12.0,
                            self.ground_y - 30.0,
                            land_x,
                            self.ground_y,
                            viable=viable,
                            manual=False,
                            planted_season=p_season or "spring",
                        )
                    )

                if s_key == "spring":
                    self.last_feedback = "🌱 Çiftçiler İlkbahar tohumları ekti! İlkbahar çiçekleri açan fidan ağaçlar yetişecek."
                elif s_key == "autumn":
                    self.last_feedback = "🍂 Çiftçiler Sonbahar tohumları ekti! Sonbahar renkli fidan ağaçlar yetişecek."
                else:
                    self.last_feedback = f"❄️ Çiftçiler {s_name} koşulunda tohum ekti; güncel mevsimde tohum tutmaz ve kaybolur."

            def plant_manual_seed(self, click_x: float, click_y: float):
                tx = clamp(click_x, 28.0, self.w - 28.0)
                viable, p_season = self.is_planting_season_valid(tx)
                start_y = min(click_y, self.ground_y - 18.0)
                self.seed_arcs.append(
                    ThrownSeedArc(tx, start_y, tx, self.ground_y, viable=viable, manual=True, planted_season=p_season or "spring")
                )
                if viable and p_season == "spring":
                    self.last_feedback = "🌸 İlkbahar tohumu ekildi! Çiçekli ilkbahar fidanı yetişecek."
                elif viable and p_season == "autumn":
                    self.last_feedback = "🍂 Sonbahar tohumu ekildi! Sonbahar çiçekli/renkli fidanı yetişecek."
                else:
                    s_name = SEASON_NAMES[int(self.season_pos) % 4]
                    self.last_feedback = f"❄️ Güncel mevsim ({s_name}) koşullarında tohum tutmaz; kısa sürede kaybolacak."

            def spawn_random_snow_character(self, x: float | None = None):
                sx = x if x is not None else random.uniform(self.w * 0.20, self.w * 0.80)
                st = SnowStack(sx, self.ground_y, initial_r=20.0, shelf_hwnd=0)
                st.balls = [20.0, 15.0, 11.5]
                st.ensure_character_if_ready()
                self.snow_stacks.append(st)
                if len(self.snow_stacks) > 16:
                    self.snow_stacks.pop(0)
                return st

            # ----------------------------------------------------------------
            # KAR KÜREME ARAÇLARI (ORTA TUŞ / MANUEL / OTOMATİK SEVİYE)
            # ----------------------------------------------------------------
            def summon_snowplows(self, reason: str = "manual"):
                """Sağdan ve soldan kar küreme araçlarını hem tabana hem de karlı dosya pencerelerine gönderir."""
                if len(self.plows) >= 8:
                    return
                # Zemin için soldan ve sağdan 2 büyük kar küreme aracı
                self.plows.append(SnowplowVehicle(-95.0, self.ground_y, direction=1, speed=155.0, shelf_hwnd=0, mini=False))
                self.plows.append(SnowplowVehicle(self.w + 95.0, self.ground_y, direction=-1, speed=155.0, shelf_hwnd=0, mini=False))

                # Kar birikmiş açık dosya pencerelerinin üstü için mini kar küreme araçları
                for sh in self.sorted_shelves:
                    if sh.bins and max(sh.bins) > 1.2:
                        d = random.choice((-1, 1))
                        sx = sh.x - 42.0 if d > 0 else sh.x + sh.w + 42.0
                        self.plows.append(SnowplowVehicle(sx, sh.y, direction=d, speed=115.0, shelf_hwnd=sh.hwnd, mini=True))

                self.plow_cooldown = 16.0
                if reason == "auto":
                    self.last_feedback = "🚜 Kar birikintisi otomatik eşiğe ulaştı! Kar küreme araçları temizliğe başladı."
                else:
                    self.last_feedback = "🚜 Kar küreme araçları sağdan ve soldan temizliğe geldi!"

            def _dispose_stack_at_edge(self, st: SnowStack, pl: SnowplowVehicle):
                """Ekran bitiş noktasına taşınan kardan adam/kartopu yığınını kar spreyine dönüştürüp temizler."""
                if st is self.dragged_stack:
                    self.dragged_stack = None
                if st is self.active_pack_stack:
                    self.active_pack_stack = None
                for cx, cy, r in st.ball_centers():
                    pieces = int(clamp(r * 0.9, 6, 16))
                    for _ in range(pieces):
                        if len(self.cascade_snow) < 420:
                            self.cascade_snow.append(
                                CascadeSnowParticle(
                                    cx + random.uniform(-r * 0.4, r * 0.4),
                                    cy + random.uniform(-r * 0.4, r * 0.4),
                                    pl.dir * random.uniform(45.0, 140.0),
                                    random.uniform(-150.0, -40.0),
                                    mass=0.0,
                                    size=random.uniform(2.0, 4.4),
                                    air_drag=1.8,
                                    life=random.uniform(0.35, 0.75),
                                )
                            )
                if st in self.snow_stacks:
                    self.snow_stacks.remove(st)

            def _step_snowplows(self, dt: float):
                if self.plow_cooldown > 0.0:
                    self.plow_cooldown = max(0.0, self.plow_cooldown - dt)

                # Karlı mevsimlerde otomatik seviye kontrolü (ekran ortasının yarısının yarısı = h/8)
                s = self.season_pos % 4.0
                if self.auto_plow_enabled and self.plow_cooldown <= 0.0 and not self.plows and (s < 1.05 or s > 3.85):
                    max_s = max(self.snow_bins) if self.snow_bins else 0.0
                    if max_s >= self.auto_plow_threshold_px:
                        self.summon_snowplows(reason="auto")

                alive = []
                n_bins = len(self.snow_bins)
                left_end_x = 18.0
                right_end_x = self.w - 18.0

                for pl in self.plows:
                    pl.x += pl.dir * pl.speed * dt
                    pl.wheel_angle = (pl.wheel_angle + pl.dir * pl.speed * dt * 6.0) % 360.0
                    pl.beacon_phase += dt * 9.5
                    pl.bounce_phase += dt * 24.0

                    blade_x = pl.x + pl.dir * (38.0 * pl.scale)

                    if pl.shelf_hwnd == 0:
                        pl.y = self.ground_y
                        # Taban karlarını küre ve sürekli kar fıskiyesi savur
                        b_idx = int(blade_x / self.BIN_W)
                        cleared_total = 0.0
                        for off in range(-2, 3):
                            ii = b_idx + off
                            if 0 <= ii < n_bins and self.snow_bins[ii] > 0.2:
                                cleared_total += self.snow_bins[ii]
                                self.snow_bins[ii] = 0.0
                        if cleared_total > 1.2:
                            spray_n = int(clamp(cleared_total * 0.14, 2, 6))
                            for _ in range(spray_n):
                                if len(self.cascade_snow) < 380:
                                    self.cascade_snow.append(
                                        CascadeSnowParticle(
                                            blade_x + random.uniform(-4.0, 4.0),
                                            self.ground_y - random.uniform(4.0, min(26.0, cleared_total * 0.5 + 8.0)),
                                            pl.dir * random.uniform(75.0, 210.0),
                                            random.uniform(-220.0, -95.0),
                                            mass=0.0,
                                            size=random.uniform(2.0, 4.8),
                                            air_drag=1.4,
                                            life=random.uniform(0.55, 1.05),
                                        )
                                    )

                        # Zemindeki kardan adam/kartopu yığınlarını bıçakla ekran bitiş noktasına taşı ve orada yok et!
                        for st in list(self.snow_stacks):
                            if st.shelf_hwnd == 0 and not st.grabbed:
                                st_r = st.balls[0] if st.balls else 14.0
                                if abs(st.x - blade_x) <= st_r + 22.0 and not st.airborne:
                                    st.vx = pl.dir * max(pl.speed, 165.0)
                                    st.vy = 0.0
                                    st.x += st.vx * dt
                                    st.x = clamp(st.x, left_end_x, right_end_x)
                                    st.angle += (st.vx * dt / max(4.0, st_r)) * 57.2958
                                    if (pl.dir > 0 and st.x >= right_end_x - 2.0) or (pl.dir < 0 and st.x <= left_end_x + 2.0):
                                        self._dispose_stack_at_edge(st, pl)
                                elif (pl.dir > 0 and st.x >= right_end_x - 2.0 and blade_x >= right_end_x - 16.0) or (
                                    pl.dir < 0 and st.x <= left_end_x + 2.0 and blade_x <= left_end_x + 16.0
                                ):
                                    if abs(st.x - blade_x) <= st_r + 36.0:
                                        self._dispose_stack_at_edge(st, pl)

                        if -140.0 <= pl.x <= self.w + 140.0:
                            alive.append(pl)
                    else:
                        if pl.shelf_hwnd not in self.window_shelves:
                            continue
                        sh = self.window_shelves[pl.shelf_hwnd]
                        pl.y = sh.y + sh.bounce_offset
                        b_idx = int((blade_x - sh.x) / sh.BIN_W)
                        cleared_total = 0.0
                        for off in range(-1, 2):
                            ii = b_idx + off
                            if 0 <= ii < len(sh.bins) and sh.bins[ii] > 0.2:
                                cleared_total += sh.bins[ii]
                                sh.bins[ii] = 0.0
                        if cleared_total > 0.8:
                            for _ in range(min(4, int(cleared_total * 0.2) + 1)):
                                if len(self.cascade_snow) < 380:
                                    self.cascade_snow.append(
                                        CascadeSnowParticle(
                                            blade_x,
                                            pl.y - 4.0,
                                            pl.dir * random.uniform(60.0, 155.0),
                                            random.uniform(-145.0, -55.0),
                                            mass=0.0,
                                            size=random.uniform(1.8, 4.0),
                                            air_drag=1.3,
                                            life=random.uniform(0.5, 0.9),
                                        )
                                    )
                        if (sh.x - 75.0) <= pl.x <= (sh.x + sh.w + 75.0):
                            alive.append(pl)

                self.plows = alive

            # ----------------------------------------------------------------
            # PENCERE ÜSTÜ KAR VE SEKME HAREKETİ FİZİĞİ (YERÇEKİMİ & İVME)
            # ----------------------------------------------------------------
            def _emit_snowman_poof(self, x: float, y: float, height: float):
                """3 top birleşip kardan figür oluştuğunda ışıltılı kar pofu patlatır."""
                cy = y - height * 0.55
                for i in range(18):
                    if len(self.cascade_snow) < 420:
                        ang = (i / 18.0) * math.tau + random.uniform(-0.18, 0.18)
                        spd = random.uniform(65.0, 185.0)
                        self.cascade_snow.append(
                            CascadeSnowParticle(
                                x + math.cos(ang) * 8.0,
                                cy + math.sin(ang) * 10.0,
                                math.cos(ang) * spd,
                                math.sin(ang) * spd - 45.0,
                                mass=0.0,
                                size=random.uniform(2.2, 4.8),
                                air_drag=2.6,
                                is_sparkle=True,
                                life=random.uniform(0.42, 0.78),
                            )
                        )

            def _shatter_stack(self, st: SnowStack):
                """Ekran ortasının üstünden düşen kartopu/kardan figür yere çarpınca paramparça olur."""
                for cx, cy, r in st.ball_centers():
                    pieces = int(clamp(r * 1.15, 8, 22))
                    for _ in range(pieces):
                        if len(self.cascade_snow) < 420:
                            ang = random.uniform(-math.pi, 0.0)
                            spd = random.uniform(55.0, 230.0)
                            self.cascade_snow.append(
                                CascadeSnowParticle(
                                    cx + random.uniform(-r * 0.55, r * 0.55),
                                    min(self.ground_y - 3.0, cy),
                                    math.cos(ang) * spd + st.vx * 0.22,
                                    math.sin(ang) * spd - random.uniform(20.0, 85.0),
                                    mass=r * 0.12,
                                    size=random.uniform(2.0, 5.0),
                                    air_drag=1.1,
                                    life=random.uniform(1.2, 2.2),
                                )
                            )

            def sync_windows(self, win_list: list[dict], dt: float):
                seen_hwnds = set()
                for info in win_list:
                    hwnd = info["hwnd"]
                    seen_hwnds.add(hwnd)
                    if hwnd not in self.window_shelves:
                        self.window_shelves[hwnd] = WindowSnowShelf(info)
                    else:
                        sh = self.window_shelves[hwnd]
                        sh.missing_time = 0.0
                        sh.z = info["z"]
                        old_x, old_y = sh.x, sh.y
                        new_x, new_y, new_w, new_h = info["x"], info["y"], info["w"], info["h"]

                        vx = (new_x - old_x) / max(0.008, dt)
                        vy = (new_y - old_y) / max(0.008, dt)
                        ay = (vy - sh.vy) / max(0.008, dt)
                        ax = (vx - sh.vx) / max(0.008, dt)

                        sh.resize_bins_if_needed(new_w)

                        # 1) Pencere hızlıca AŞAĞI çekildiğinde veya aniden kaydırıldığında (ivme + yerçekimi!)
                        sudden_slide = abs(vx) > 480.0 or abs(ax) > 2600.0
                        if vy > 260.0 or sudden_slide:
                            detach_ratio = clamp((max(vy, abs(vx) * 0.7) - 210.0) / 680.0, 0.30, 0.94)
                            for i in range(len(sh.bins)):
                                amt = sh.bins[i] * detach_ratio
                                if amt > 0.45:
                                    sh.bins[i] -= amt
                                    if random.random() < 0.65 and len(self.cascade_snow) < 380:
                                        px = old_x + i * sh.BIN_W + random.uniform(0, sh.BIN_W)
                                        py = old_y - sh.bins[i] - 2.0
                                        self.cascade_snow.append(
                                            CascadeSnowParticle(
                                                px,
                                                py,
                                                vx * 0.08 + random.uniform(-32.0, 32.0),
                                                random.uniform(-12.0, 38.0),
                                                mass=amt * 0.80,
                                                size=clamp(1.8 + amt * 0.24, 1.8, 5.2),
                                                air_drag=1.55,
                                            )
                                        )
                            # Üstündeki kartopları / kardan figürler aniden kaydırılan pencereden düşer
                            for st in self.snow_stacks:
                                if st.shelf_hwnd == hwnd and not st.grabbed:
                                    st.shelf_hwnd = 0
                                    st.airborne = True
                                    st.fall_start_y = old_y
                                    st.peak_y = old_y
                                    st.ignore_shelf_hwnd = hwnd
                                    st.ignore_shelf_timer = 0.22
                                    st.vx = clamp(-vx * 0.12, -160.0, 160.0)
                                    st.vy = 20.0

                        # 2) Pencere hızlıca YUKARI kaldırıldığında: Zıplatma ivmesi
                        elif (sh.vy < -210.0 and ay > 1200.0) or vy < -440.0:
                            impulse = clamp(abs(min(sh.vy, vy)) * 0.62, 130.0, 460.0)
                            sh.bounce_vel = min(sh.bounce_vel, -impulse)
                            for st in self.snow_stacks:
                                if st.shelf_hwnd == hwnd and not st.grabbed:
                                    st.shelf_hwnd = 0
                                    st.airborne = True
                                    st.fall_start_y = new_y
                                    st.peak_y = new_y
                                    st.vy = -impulse * 0.88
                                    st.vx += vx * 0.20

                        # Zıplatma yerçekimi
                        if sh.bounce_offset < 0.0 or sh.bounce_vel != 0.0:
                            sh.bounce_vel += 980.0 * dt
                            sh.bounce_offset += sh.bounce_vel * dt
                            if sh.bounce_offset >= 0.0:
                                sh.bounce_offset = 0.0
                                sh.bounce_vel = -sh.bounce_vel * 0.40 if sh.bounce_vel > 90.0 else 0.0

                        # Pencere sakin hareket ediyorsa üzerindeki kartopları pencereyle birlikte gider
                        dx_win = new_x - old_x
                        for st in self.snow_stacks:
                            if st.shelf_hwnd == hwnd and not st.grabbed and not st.airborne:
                                st.x = clamp(st.x + dx_win, new_x + 4.0, new_x + new_w - 4.0)
                                st.y = new_y + sh.bounce_offset

                        sh.x, sh.y, sh.w, sh.h = new_x, new_y, new_w, new_h
                        sh.vx, sh.vy = vx, vy

                # Kapanan / küçültülen pencerelerin üstündeki kar ince kar perdesi halinde dökülür
                for hwnd in list(self.window_shelves.keys()):
                    if hwnd not in seen_hwnds:
                        sh = self.window_shelves[hwnd]
                        sh.missing_time += dt
                        if sh.missing_time >= 0.10:
                            for i, val in enumerate(sh.bins):
                                if val > 0.35:
                                    grains = 2 if val > 3.5 else 1
                                    for _ in range(grains):
                                        if len(self.cascade_snow) < 420:
                                            self.cascade_snow.append(
                                                CascadeSnowParticle(
                                                    sh.x + i * sh.BIN_W + random.uniform(0.0, sh.BIN_W),
                                                    sh.y - random.uniform(0.0, val * 0.8),
                                                    random.uniform(-22.0, 22.0),
                                                    random.uniform(-8.0, 45.0),
                                                    mass=(val / grains) * 1.05,
                                                    size=random.uniform(1.6, 3.8),
                                                    air_drag=1.85,
                                                    life=random.uniform(2.0, 3.6),
                                                )
                                            )
                            for st in self.snow_stacks:
                                if st.shelf_hwnd == hwnd:
                                    st.shelf_hwnd = 0
                                    st.airborne = True
                                    st.fall_start_y = sh.y
                                    st.peak_y = sh.y
                            del self.window_shelves[hwnd]

                self.sorted_shelves = sorted(self.window_shelves.values(), key=lambda s: s.z)

            def _is_point_occluded_above(self, x: float, y: float, max_z: int) -> bool:
                for sh in self.sorted_shelves:
                    if sh.z >= max_z:
                        break
                    if sh.x <= x <= sh.x + sh.w and sh.y <= y <= sh.y + sh.h:
                        return True
                return False

            # ----------------------------------------------------------------
            # FARE ETKİLEŞİMLERİ:
            # - SAĞ TIK (RMB): Kar üstünde minik kartopu oluştur (her tıklamada yeni!)
            # - İMLEÇ (TIKLAMADAN): Tek kartopunun sağından/soldan it -> yuvarlanıp büyüsün!
            # - SOL TIK (LMB): Kartopunu veya komple kardan figürü tut, sürükle ve üst üste koy!
            # ----------------------------------------------------------------
            def handle_snow_mouse(
                self,
                dt: float,
                mx: float,
                my: float,
                mvx: float,
                mvy: float,
                lmb_down: bool,
                lmb_pressed: bool,
                lmb_released: bool,
                rmb_down: bool,
                rmb_pressed: bool,
            ):
                # 1) SAĞ TIK: Masaüstünde kar üstünde minik kartopu oluştur (açık klasör/dosya pencerelerinin üzerinde değil)
                if rmb_pressed:
                    surf_hwnd, surf_y, avail_snow = self._find_snow_surface_near_cursor(mx, my)
                    if surf_hwnd == 0 and avail_snow >= 0.30 and len(self.snow_stacks) < 22:
                        st = SnowStack(mx, surf_y, initial_r=7.5, shelf_hwnd=0)
                        st.being_packed = True
                        self.snow_stacks.append(st)
                        self.active_pack_stack = st
                        self._consume_surface_snow(mx, 0, 0.9)
                elif rmb_down and self.active_pack_stack is not None:
                    self.pack_fx_phase += dt * 11.0
                    st = self.active_pack_stack
                    if st in self.snow_stacks and len(st.balls) == 1:
                        st.balls[0] = min(11.5, st.balls[0] + dt * 3.2)
                        self._consume_surface_snow(st.x, st.shelf_hwnd, dt * 1.4)
                else:
                    if self.active_pack_stack is not None:
                        self.active_pack_stack.being_packed = False
                        self.active_pack_stack = None

                # 2) SOL TIK (Tohum modu kapalıyken): Kartopunu veya komple kardan figürü TUT, SÜRÜKLE ve FIRLAT
                if not self.seed_mode:
                    if lmb_pressed and self.dragged_stack is None:
                        for st in reversed(self.snow_stacks):
                            if st.hit_test(mx, my):
                                st.grabbed = True
                                st.airborne = False
                                st.shelf_hwnd = 0
                                st.vx = 0.0
                                st.vy = 0.0
                                st.grab_off_x = st.x - mx
                                st.grab_off_y = st.y - my
                                self._throw_vx = 0.0
                                self._throw_vy = 0.0
                                self.dragged_stack = st
                                break
                    elif lmb_down and self.dragged_stack is not None:
                        st = self.dragged_stack
                        st.x = clamp(mx + st.grab_off_x, 16.0, self.w - 16.0)
                        st.y = clamp(my + st.grab_off_y, 24.0, self.ground_y)
                        self._throw_vx = lerp(self._throw_vx, mvx, clamp(dt * 18.0, 0.0, 1.0))
                        self._throw_vy = lerp(self._throw_vy, mvy, clamp(dt * 18.0, 0.0, 1.0))
                    elif lmb_released and self.dragged_stack is not None:
                        st = self.dragged_stack
                        st.grabbed = False
                        self.dragged_stack = None
                        self._try_drop_or_stack(st, self._throw_vx, self._throw_vy)

                # 3) TIKLAMA OLMADAN NORMAL İMLEÇ İLE SAĞDAN / SOLDAN İTME -> YUVARLANARAK BÜYÜYEN KARTOPU!
                if not lmb_down and not rmb_down:
                    for st in self.snow_stacks:
                        if st.airborne or st.grabbed or len(st.balls) != 1:
                            continue
                        r = st.balls[0]
                        cy = st.y - r * 0.90
                        dx = st.x - mx
                        dy = cy - my
                        if abs(dy) <= r + 14.0 and 0.5 < abs(dx) <= r + 18.0:
                            push_dir = 1.0 if dx > 0.0 else -1.0
                            push_spd = clamp(abs(mvx) * 0.42 + 95.0, 85.0, 260.0)
                            if (push_dir > 0.0 and mvx >= -15.0) or (push_dir < 0.0 and mvx <= 15.0):
                                st.vx = push_dir * push_spd

            def _try_drop_or_stack(self, dragged: SnowStack, throw_vx: float = 0.0, throw_vy: float = 0.0):
                """Sürüklenen kartopunu başka bir kartopunun/figürün üstüne koyar veya fırlatır."""
                throw_speed = math.hypot(throw_vx, throw_vy)
                if throw_speed < 480.0:
                    for target in self.snow_stacks:
                        if target is dragged or target.airborne:
                            continue
                        t_top_y = target.y - target.total_height()
                        base_r = target.balls[0]
                        if abs(dragged.x - target.x) <= max(base_r + 26.0, 36.0) and abs(dragged.y - t_top_y) <= 62.0:
                            had_char = target.scenario is not None
                            pref_sc = dragged.scenario or target.scenario
                            target.balls.extend(dragged.balls)
                            if len(target.balls) > 7:
                                target.balls = target.balls[:7]
                            target.ensure_character_if_ready(prefer_scenario=pref_sc)
                            target.squash_y = 0.80
                            target.squash_vel = 3.2
                            if dragged in self.snow_stacks:
                                self.snow_stacks.remove(dragged)
                            if (not had_char) and target.scenario is not None:
                                self._emit_snowman_poof(target.x, target.y, target.total_height())
                                names = {"snowman": "⛄ Kardan adam", "snowwoman": "👩 Kar kadın", "snowchild": "🧒 Kardan çocuk"}
                                self.last_feedback = f"Tebrikler! 3 kartopu üst üste kondu → {names.get(target.scenario, 'Kardan figür')} oluştu!"
                            elif len(target.balls) > 3:
                                self._emit_snowman_poof(target.x, target.y, target.total_height())
                                self.last_feedback = f"❄️ Yükseklik arttı! ({len(target.balls)} katlı kardan kule)"
                            return

                dragged.airborne = True
                dragged.fall_start_y = dragged.y
                dragged.peak_y = dragged.y
                if throw_speed > 120.0:
                    dragged.vx = clamp(throw_vx * 0.68, -860.0, 860.0)
                    dragged.vy = clamp(throw_vy * 0.68, -940.0, 480.0)
                else:
                    dragged.vx = clamp(throw_vx * 0.25, -120.0, 120.0)
                    dragged.vy = 15.0

            def _find_snow_surface_near_cursor(self, mx: float, my: float) -> tuple[int, float, float]:
                idx = int(clamp(mx / self.BIN_W, 0, len(self.snow_bins) - 1))
                top_g = self.ground_y - self.snow_bins[idx]
                if my >= (top_g - 56.0):
                    return (0, self.ground_y - self.snow_bins[idx] * 0.45, self.snow_bins[idx])
                return (-1, my, 0.0)

            def _consume_surface_snow(self, x: float, hwnd: int, amount: float) -> float:
                if hwnd == 0:
                    idx = int(clamp(x / self.BIN_W, 0, len(self.snow_bins) - 1))
                    taken = min(self.snow_bins[idx], amount)
                    self.snow_bins[idx] = max(0.0, self.snow_bins[idx] - taken)
                    return taken
                elif hwnd in self.window_shelves:
                    sh = self.window_shelves[hwnd]
                    idx = int(clamp((x - sh.x) / sh.BIN_W, 0, len(sh.bins) - 1))
                    taken = min(sh.bins[idx], amount)
                    sh.bins[idx] = max(0.0, sh.bins[idx] - taken)
                    return taken
                return 0.0

            def _step_snow_stacks(self, dt: float, accel_mult: float):
                mid_y = self.h * 0.5
                melt_rate = 0.0
                if self.temperature > 2.5 or self.sun_intensity > 0.55:
                    melt_rate = (
                        max(0.0, self.temperature - 2.0) * 0.08 + max(0.0, self.sun_intensity - 0.50) * 0.90
                    ) * dt * accel_mult

                alive = []
                for st in self.snow_stacks:
                    st.pop_anim = min(1.0, st.pop_anim + dt * 3.8)
                    if st.ignore_shelf_timer > 0.0:
                        st.ignore_shelf_timer = max(0.0, st.ignore_shelf_timer - dt)
                        if st.ignore_shelf_timer <= 0.0:
                            st.ignore_shelf_hwnd = 0

                    # Elastik ezilme-esnemesi yay fiziği
                    if abs(st.squash_y - 1.0) > 0.002 or abs(st.squash_vel) > 0.005:
                        st.squash_vel += (1.0 - st.squash_y) * 140.0 * dt
                        st.squash_vel *= max(0.0, 1.0 - 11.0 * dt)
                        st.squash_y = clamp(st.squash_y + st.squash_vel * dt, 0.68, 1.32)
                    else:
                        st.squash_y = 1.0
                        st.squash_vel = 0.0

                    if melt_rate > 0.0 and not st.grabbed and not st.being_packed:
                        st.health -= melt_rate * 0.04
                        if st.health <= 0.16:
                            continue

                    if st.grabbed or st.being_packed:
                        alive.append(st)
                        continue

                    if st.airborne:
                        st.vy += 1020.0 * dt
                        st.x += (st.vx + self.eff_wind * 0.10) * dt
                        st.y += st.vy * dt
                        if st.y < st.peak_y:
                            st.peak_y = st.y
                        if len(st.balls) == 1:
                            st.angle += st.vx * dt * 1.9

                        margin = st.balls[0] + 6.0
                        if st.x < margin:
                            st.x = margin
                            st.vx = abs(st.vx) * 0.55
                        elif st.x > self.w - margin:
                            st.x = self.w - margin
                            st.vx = -abs(st.vx) * 0.55

                        landed = False
                        if not landed and st.y >= self.ground_y:
                            st.y = self.ground_y
                            high_drop = (st.fall_start_y < mid_y and st.vy > 240.0) or (st.peak_y < mid_y * 0.55 and st.vy > 680.0)
                            if high_drop:
                                self._shatter_stack(st)
                                continue
                            else:
                                if st.vy > 195.0:
                                    st.squash_y = clamp(1.0 - st.vy * 0.00055, 0.72, 0.92)
                                    st.vy = -st.vy * 0.30
                                    st.vx *= 0.72
                                    st.fall_start_y = self.ground_y
                                    st.peak_y = self.ground_y
                                else:
                                    st.airborne = False
                                    st.shelf_hwnd = 0
                                    st.vy = 0.0
                                    st.vx *= 0.55
                                    st.squash_y = 0.88
                    else:
                        if len(st.balls) == 1 and abs(st.vx) > 0.5:
                            dx = st.vx * dt
                            st.x += dx
                            st.vx *= max(0.0, 1.0 - 2.2 * dt)
                            if abs(st.vx) < 2.0:
                                st.vx = 0.0
                            step_d = abs(dx)
                            st.angle += (dx / max(4.0, st.balls[0])) * 57.2958
                            gathered = self._consume_surface_snow(st.x, st.shelf_hwnd, step_d * 0.045)
                            st.balls[0] = min(22.0, st.balls[0] + step_d * 0.015 + gathered * 0.36)

                        st.shelf_hwnd = 0
                        st.x = clamp(st.x, 18.0, self.w - 18.0)
                        idx = int(clamp(st.x / self.BIN_W, 0, len(self.snow_bins) - 1))
                        st.y = self.ground_y - self.snow_bins[idx] * 0.30

                    alive.append(st)
                self.snow_stacks = alive

            def _step_cascade_snow(self, dt: float):
                alive = []
                n_bins = len(self.snow_bins)
                max_g = self.max_ground_snow_px
                for cp in self.cascade_snow:
                    cp.life -= dt
                    if cp.life <= 0.0:
                        continue
                    grav = 260.0 if cp.is_sparkle else 640.0
                    cp.vy += grav * dt
                    cp.vy = min(cp.vy, 340.0 if cp.air_drag > 1.3 else 780.0)
                    flutter = math.sin(self.elapsed * 5.2 + cp.flutter_phase) * (24.0 if cp.air_drag > 1.3 else 6.0)
                    cp.x += (cp.vx + flutter + self.eff_wind * 0.24) * dt
                    cp.y += cp.vy * dt
                    drag_f = max(0.0, 1.0 - cp.air_drag * dt)
                    cp.vx *= drag_f
                    if cp.life < 0.35:
                        cp.alpha = clamp((cp.life / 0.35) * 245.0, 0.0, 245.0)

                    landed = False
                    if cp.mass > 0.0 and cp.vy > 0.0:
                        for sh in self.sorted_shelves:
                            if sh.x <= cp.x <= sh.x + sh.w and (sh.y - 6.0) <= cp.y <= (sh.y + 16.0):
                                if not self._is_point_occluded_above(cp.x, sh.y, sh.z):
                                    idx = int(clamp((cp.x - sh.x) / sh.BIN_W, 0, len(sh.bins) - 1))
                                    sh.bins[idx] = min(28.0, sh.bins[idx] + cp.mass * 0.72 * sh.drift_bias[idx])
                                    landed = True
                                    break

                    if not landed and cp.y >= self.ground_y - 2.0:
                        if cp.mass > 0.0:
                            idx = int(clamp(cp.x / self.BIN_W, 0, n_bins - 1))
                            for off, wf in ((0, 0.65), (-1, 0.25), (1, 0.25)):
                                ii = idx + off
                                if 0 <= ii < n_bins:
                                    self.snow_bins[ii] = min(max_g, self.snow_bins[ii] + cp.mass * wf * self.ground_drift_profile[ii])
                        landed = True

                    if not landed and -50.0 <= cp.x <= self.w + 50.0 and cp.y < self.h + 40.0:
                        alive.append(cp)
                self.cascade_snow = alive

            # ----------------------------------------------------------------
            # DOĞA DÖNGÜSÜ: EKEN ÇİFTÇİLER, TOHUM YAYLARI VE MEVSİMSEL FİDAN AĞAÇLAR
            # ----------------------------------------------------------------
            def _step_nature_lifecycle(self, dt: float, s: float, accel_mult: float):
                avg_snow = sum(self.snow_bins) / max(1, len(self.snow_bins))

                if self.farmer_sowing_boost > 0.0:
                    self.farmer_sowing_boost = max(0.0, self.farmer_sowing_boost - dt)

                if 0.92 <= s < 3.65 and avg_snow < 6.0:
                    target_g = clamp(1.0 - avg_snow / 6.0, 0.0, 1.0)
                    if s < 1.30:
                        target_g *= smoothstep(0.92, 1.30, s)
                    self.grass_emergence = lerp(self.grass_emergence, target_g, clamp(dt * 1.4 * accel_mult, 0.0, 1.0))
                else:
                    self.grass_emergence = lerp(self.grass_emergence, 0.0, clamp(dt * 1.2 * accel_mult, 0.0, 1.0))

                cur_idx = int(s) % 4
                desired_farmers = 0
                if self.show_scenery and len(self.plants) < 9:
                    if self.farmer_sowing_boost > 0.0:
                        desired_farmers = 2
                    elif avg_snow < 5.0:
                        if cur_idx == 1:
                            desired_farmers = 2
                        elif cur_idx == 3:
                            desired_farmers = 2

                if len(self.farmers) < desired_farmers:
                    self.farmer_spawn_timer -= dt * accel_mult
                    if self.farmer_spawn_timer <= 0.0:
                        self.farmer_spawn_timer = random.uniform(2.6, 4.8)
                        from_left = random.random() < 0.5
                        sx = -35.0 if from_left else self.w + 35.0
                        ex = self.w + 45.0 if from_left else -45.0
                        shirt = random.choice([(68, 138, 198), (206, 98, 72), (82, 162, 108), (186, 142, 66)])
                        hat = random.choice([(224, 192, 118), (196, 158, 92), (146, 104, 64)])
                        self.farmers.append(SowingFarmer(sx, ex, random.uniform(44.0, 62.0), shirt, hat))

                alive_farmers = []
                for fm in self.farmers:
                    fm.x += fm.dir * fm.speed * dt
                    fm.walk_phase += dt * fm.speed * 0.14
                    if fm.throw_anim > 0.0:
                        fm.throw_anim = max(0.0, fm.throw_anim - dt * 2.1)
                        if not fm.thrown_this_swing and fm.throw_anim <= 0.55:
                            fm.thrown_this_swing = True
                            hand_x = fm.x + fm.dir * 14.0
                            hand_y = self.ground_y - 30.0
                            land_x = clamp(fm.x + fm.dir * random.uniform(75.0, 155.0), 65.0, self.w - 65.0)
                            too_close = any(abs(pl.x - land_x) < 105.0 for pl in self.plants)
                            if not too_close and len(self.plants) < 9:
                                viable, p_season = self.is_planting_season_valid(land_x)
                                self.seed_arcs.append(
                                    ThrownSeedArc(
                                        hand_x,
                                        hand_y,
                                        land_x,
                                        self.ground_y,
                                        viable=viable,
                                        manual=False,
                                        planted_season=p_season or "spring",
                                    )
                                )
                    else:
                        fm.throw_cooldown -= dt
                        if fm.throw_cooldown <= 0.0 and 60.0 < fm.x < self.w - 60.0 and desired_farmers > 0:
                            fm.throw_anim = 1.0
                            fm.thrown_this_swing = False
                            fm.throw_cooldown = random.uniform(2.2, 4.2)

                    if -65.0 <= fm.x <= self.w + 65.0:
                        alive_farmers.append(fm)
                self.farmers = alive_farmers

                # Havadaki tohum yaylarını ilerlet ve yere indiklerinde bitki oluştur
                alive_arcs = []
                for arc in self.seed_arcs:
                    arc.t += dt / max(0.08, arc.duration)
                    px, py = arc.pos_at(arc.t)
                    arc.trail.append((px, py))
                    if len(arc.trail) > 14:
                        arc.trail.pop(0)
                    if arc.t >= 1.0:
                        if len(self.plants) < 10:
                            self.plants.append(
                                LifecyclePlant(
                                    arc.x1,
                                    self.ground_y,
                                    arc.viable,
                                    self.h,
                                    planted_season=arc.planted_season,
                                )
                            )
                    else:
                        alive_arcs.append(arc)
                self.seed_arcs = alive_arcs

                # Tutan tohumlar İlkbahar ve Sonbahar'da canlı büyür; diğer mevsimlerde donuk kalır
                if cur_idx in (1, 3):
                    season_growth_mult = 1.45
                elif cur_idx == 2:
                    season_growth_mult = 0.85
                else:
                    season_growth_mult = 0.0

                alive_plants = []
                for pl in self.plants:
                    pl.ground_y = self.ground_y
                    if not pl.viable:
                        pl.decay_elapsed += dt
                        if pl.decay_elapsed >= pl.decay_limit:
                            continue
                        if pl.decay_elapsed > pl.decay_limit - 3.0:
                            pl.alpha = clamp((pl.decay_limit - pl.decay_elapsed) / 3.0, 0.0, 1.0)
                        alive_plants.append(pl)
                        continue

                    if pl.progress < 1.0 and season_growth_mult > 0.0:
                        pl.progress = min(1.0, pl.progress + (dt * season_growth_mult * accel_mult) / pl.growth_duration)

                    if pl.stage >= 2:
                        tree_scale = smoothstep(0.18, 0.92, pl.progress)
                        max_d = 2 if pl.stage == 2 else (3 if pl.stage == 3 else 4)
                        self._update_branch_11slice(
                            pl.root,
                            pl.x,
                            self.ground_y + 2.0,
                            0.0,
                            self.eff_wind,
                            self.gust_factor,
                            dt,
                            accel_mult,
                            s,
                            tree_scale=clamp(0.36 + tree_scale * 0.72, 0.36, 1.08),
                            max_visible_depth=max_d,
                            planted_season=pl.planted_season,
                        )
                    alive_plants.append(pl)
                self.plants = alive_plants

                for at in self.anchor_trees:
                    self._update_branch_11slice(
                        at.root,
                        at.x,
                        self.ground_y + 2.0,
                        0.0,
                        self.eff_wind,
                        self.gust_factor,
                        dt,
                        accel_mult,
                        s,
                        tree_scale=1.0,
                        max_visible_depth=4,
                        planted_season=at.planted_season,
                    )

            def _update_branch_11slice(
                self,
                br: TreeBranch,
                x0: float,
                y0: float,
                parent_ang: float,
                eff_wind: float,
                gust_factor: float,
                dt: float,
                accel_mult: float,
                s: float,
                tree_scale: float,
                max_visible_depth: int,
                planted_season: str = "spring",
            ):
                if br.depth > max_visible_depth:
                    br.visible_scale = 0.0
                    return

                br.visible_scale = tree_scale
                base_ang = (parent_ang + br.rel_angle) if br.depth > 0 else br.rel_angle
                seg_len = (br.base_length * tree_scale) / SLICE_COUNT
                br.cur_thickness = max(1.2, br.base_thickness * tree_scale)

                wind_norm = eff_wind / 95.0
                flutter_amp = (0.045 + gust_factor * 0.26 + abs(wind_norm) * 0.14) * (0.45 + br.depth * 0.34)
                flutter_wave = (
                    math.sin(self.elapsed * (2.6 + br.depth * 0.55) + br.sway_phase) * 0.65
                    + math.sin(self.elapsed * (5.2 + br.depth * 0.85) + br.sway_phase * 1.7) * 0.35
                ) * flutter_amp

                total_bend = clamp(wind_norm * (0.14 + br.depth * 0.13) + flutter_wave, -1.25, 1.25)

                cx, cy = x0, y0
                pts = br.pts
                angs = br.slice_angles
                pts[0] = (cx, cy)
                angs[0] = base_ang
                cur_ang = base_ang

                for i in range(1, SLICE_COUNT + 1):
                    cur_ang = base_ang + total_bend * SLICE_U2[i]
                    cx += math.cos(cur_ang) * seg_len
                    cy += math.sin(cur_ang) * seg_len
                    pts[i] = (cx, cy)
                    angs[i] = cur_ang

                if (s < 0.96 or s > 3.92) and self.temperature <= 1.2 and self.weather_mode != "sunny":
                    if br.depth >= 1 and abs(math.cos(cur_ang)) > 0.20 and self.snow_density > 20:
                        br.snow_load = min(1.0, br.snow_load + dt * 0.052 * (self.snow_density / 200.0) * accel_mult)
                elif br.snow_load > 0.0:
                    melt = (max(0.1, self.temperature * 0.035) + self.sun_intensity * 0.24) * dt * accel_mult
                    prev_load = br.snow_load
                    br.snow_load = max(0.0, br.snow_load - melt)
                    if prev_load > 0.06 and random.random() < melt * 4.5:
                        p_mid = pts[random.randint(2, SLICE_COUNT)]
                        self.spawn_melt_drop(p_mid[0], p_mid[1])

                # Rüzgar şiddeti en üst seviyeye (>= 90) getirildiğinde kışın kar birikintileri düşer
                if self.wind_gust >= 90.0 and br.snow_load > 0.02:
                    shed_rate = ((self.wind_gust - 88.0) / 12.0) * 0.65 * dt * accel_mult
                    prev_sn = br.snow_load
                    br.snow_load = max(0.0, br.snow_load - shed_rate)
                    if prev_sn > 0.08 and random.random() < shed_rate * 5.0 and len(self.cascade_snow) < 380:
                        p_sn = pts[random.randint(2, SLICE_COUNT)]
                        self.cascade_snow.append(
                            CascadeSnowParticle(
                                p_sn[0] + random.uniform(-6.0, 6.0),
                                p_sn[1] - 2.0,
                                self.eff_wind * 0.25 + random.uniform(-25.0, 25.0),
                                random.uniform(10.0, 45.0),
                                mass=0.45,
                                size=random.uniform(2.0, 4.2),
                                air_drag=1.4,
                                life=random.uniform(1.0, 2.2),
                            )
                        )

                for lf in br.leaves:
                    si = lf.slice_idx
                    px, py = pts[si]
                    ang_s = angs[si]
                    lf.wx = px - math.sin(ang_s) * lf.side_off * tree_scale
                    lf.wy = py + math.cos(ang_s) * lf.side_off * tree_scale
                    lf.w_ang = ang_s + lf.base_ang + flutter_wave * 0.85

                    # Rüzgar şiddeti en üst seviyeye (>= 90) getirildiğinde yapraklar yavaş yavaş az adetlerde kopar
                    if lf.attached and lf.growth > 0.15 and self.wind_gust >= 90.0:
                        gust_top = clamp((self.wind_gust - 89.0) / 11.0, 0.05, 1.0)
                        if random.random() < (0.14 * gust_top) * dt * accel_mult:
                            lf.attached = False
                            lf.growth = 0.0
                            c_idx = lf.autumn_idx if (lf.autumn_mix > 0.45 or planted_season == "autumn") else lf.green_idx
                            self.spawn_detached_leaf(lf.wx, lf.wy, c_idx, lf.max_size * tree_scale)
                            continue

                    if planted_season == "spring":
                        lf.attached = True
                        lf.growth = lerp(lf.growth, 1.0, clamp(dt * 3.5 * accel_mult, 0.0, 1.0))
                        lf.blossom_mix = lerp(lf.blossom_mix, 0.92, clamp(dt * 3.2 * accel_mult, 0.0, 1.0))
                        lf.autumn_mix = 0.0
                    elif planted_season == "autumn":
                        lf.attached = True
                        lf.growth = lerp(lf.growth, 1.0, clamp(dt * 3.5 * accel_mult, 0.0, 1.0))
                        lf.blossom_mix = 0.0
                        lf.autumn_mix = lerp(lf.autumn_mix, 0.95, clamp(dt * 3.2 * accel_mult, 0.0, 1.0))
                    else:
                        if 0.94 <= s < 2.0:
                            local_sp = (s - 0.94) / 1.06
                            target_g = smoothstep(lf.birth_order * 0.34, lf.birth_order * 0.34 + 0.28, local_sp)
                            lf.attached = True
                            lf.growth = lerp(lf.growth, target_g, clamp(dt * 3.2 * accel_mult, 0.0, 1.0))
                            target_bl = 1.0 - smoothstep(0.32 + lf.birth_order * 0.2, 0.68 + lf.birth_order * 0.2, local_sp)
                            lf.blossom_mix = lerp(lf.blossom_mix, target_bl, clamp(dt * 3.0 * accel_mult, 0.0, 1.0))
                            lf.autumn_mix = 0.0
                        elif 2.0 <= s < 3.0:
                            lf.attached = True
                            lf.growth = lerp(lf.growth, 1.0, clamp(dt * 3.0 * accel_mult, 0.0, 1.0))
                            lf.blossom_mix = lerp(lf.blossom_mix, 0.0, clamp(dt * 4.0 * accel_mult, 0.0, 1.0))
                            lf.autumn_mix = 0.0
                        elif 3.0 <= s < 3.94:
                            local_au = (s - 3.0) / 0.94
                            target_au = smoothstep(lf.birth_order * 0.36, lf.birth_order * 0.36 + 0.38, local_au)
                            lf.autumn_mix = lerp(lf.autumn_mix, target_au, clamp(dt * 3.2 * accel_mult, 0.0, 1.0))
                            lf.blossom_mix = 0.0
                            if lf.attached and local_au > 0.22 + lf.birth_order * 0.40:
                                wind_pull = 1.0 + (abs(eff_wind) / 36.0) + gust_factor * 3.2
                                if local_au > 0.90 or random.random() < (0.16 + local_au * 0.72) * wind_pull * dt * accel_mult:
                                    lf.attached = False
                                    lf.growth = 0.0
                                    self.spawn_detached_leaf(lf.wx, lf.wy, lf.autumn_idx, lf.max_size * tree_scale)
                        else:
                            if lf.attached and (random.random() < dt * 2.8 * accel_mult or (0.08 < s < 0.90)):
                                lf.attached = False
                                lf.growth = 0.0

                tip_x, tip_y = pts[SLICE_COUNT]
                tip_ang = angs[SLICE_COUNT]
                for ch in br.children:
                    self._update_branch_11slice(
                        ch,
                        tip_x,
                        tip_y,
                        tip_ang,
                        eff_wind,
                        gust_factor,
                        dt,
                        accel_mult,
                        s,
                        tree_scale,
                        max_visible_depth,
                        planted_season=planted_season,
                    )

            # ----------------------------------------------------------------
            # ATMOSFER PARÇACIKLARI VE RÜZGAR ÇİZGİLERİ
            # ----------------------------------------------------------------
            def _spawn_ambient_particle(self, p: AirParticle, random_y: bool = False):
                s = self.season_pos % 4.0
                p.active = True
                p.push_vx = p.push_vy = 0.0
                p.phase = random.uniform(0.0, math.tau)
                p.freq = random.uniform(1.1, 2.5)
                p.x = random.uniform(-40.0, self.w + 40.0)
                p.y = random.uniform(-40.0, self.ground_y - 20.0) if random_y else random.uniform(-65.0, -8.0)

                if (self.weather_mode == "stormy" and (s < 1.12 or s > 3.78)) or s < 1.02 or s > 3.90:
                    kind = "snow"
                elif 1.02 <= s < 1.82:
                    kind = "petal"
                elif 1.82 <= s < 3.02:
                    kind = "mote"
                else:
                    kind = "leaf"

                p.kind = kind
                if kind == "snow":
                    p.layer = random.choices((0, 1, 2), weights=(40, 38, 22))[0]
                    p.variant = random.randint(0, 1)
                    p.vy = 36.0 + p.layer * 26.0 + random.uniform(-6.0, 14.0)
                    p.vx = random.uniform(-8.0, 8.0)
                    p.size = 2.6 + p.layer * 2.4
                    p.angle = random.uniform(0.0, 360.0)
                    p.spin = random.uniform(-45.0, 45.0)
                    p.alpha = 230.0
                elif kind == "petal":
                    p.color_idx = random.randint(0, len(SPRING_BLOSSOMS) - 1)
                    p.vy = random.uniform(24.0, 44.0)
                    p.vx = random.uniform(-14.0, 14.0)
                    p.size = random.uniform(5.0, 7.5)
                    p.angle = random.uniform(0.0, 360.0)
                    p.spin = random.uniform(-65.0, 65.0)
                    p.alpha = 232.0
                elif kind == "mote":
                    p.y = random.uniform(self.h * 0.25, self.ground_y - 12.0)
                    p.color_idx = 1 if ((self.day_hour < 6.0 or self.day_hour > 19.6) and not self.accelerated) else 0
                    p.vy = random.uniform(-16.0, 10.0)
                    p.vx = random.uniform(-12.0, 12.0)
                    p.size = random.uniform(2.5, 4.5)
                    p.max_life = p.life = random.uniform(2.4, 5.2)
                    p.alpha = 185.0
                elif kind == "leaf":
                    p.color_idx = random.randint(0, len(AUTUMN_PALETTE) - 1)
                    p.vy = random.uniform(42.0, 68.0)
                    p.vx = random.uniform(-18.0, 18.0)
                    p.size = random.uniform(6.5, 9.8)
                    p.angle = random.uniform(0.0, 360.0)
                    p.spin = random.uniform(-90.0, 90.0)
                    p.alpha = 242.0

            def spawn_detached_leaf(self, x: float, y: float, color_idx: int, size: float):
                p = self._get_free_particle()
                if p is None:
                    return
                p.active = True
                p.kind = "leaf"
                p.x, p.y = x, y
                p.vx = self.eff_wind * 0.65 + random.uniform(-18.0, 18.0)
                p.vy = random.uniform(26.0, 52.0)
                p.push_vx = p.push_vy = 0.0
                p.color_idx = color_idx
                p.size = max(4.5, size)
                p.angle = random.uniform(0.0, 360.0)
                p.spin = random.uniform(-120.0, 120.0)
                p.phase = random.uniform(0.0, math.tau)
                p.freq = random.uniform(1.8, 3.2)
                p.alpha = 248.0

            def spawn_melt_drop(self, x: float, y: float):
                p = self._get_free_particle()
                if p is None:
                    return
                p.active = True
                p.kind = "drop"
                p.x, p.y = x, y
                p.vx = self.eff_wind * 0.10
                p.vy = random.uniform(45.0, 90.0)
                p.push_vx = p.push_vy = 0.0
                p.size = random.uniform(2.3, 3.5)
                p.alpha = 225.0

            def _step_wind_streaks(self, dt: float):
                storm_intensity = max(0.0, (abs(self.eff_wind) - 82.0) / 110.0) + max(0.0, (self.wind_gust - 62.0) / 65.0)
                if storm_intensity > 0.12 and len(self.wind_streaks) < 22:
                    if random.random() < clamp(storm_intensity * dt * 14.0, 0.0, 0.90):
                        w_dir = 1.0 if self.eff_wind >= 0 else -1.0
                        sx = -140.0 if w_dir > 0 else self.w + 140.0
                        sy = random.uniform(self.h * 0.06, self.ground_y - 35.0)
                        spd = max(420.0, abs(self.eff_wind) * 4.8)
                        length = random.uniform(95.0, 220.0) * clamp(0.75 + storm_intensity * 0.55, 0.75, 1.6)
                        self.wind_streaks.append(
                            WindStreak(sx, sy, length, w_dir * spd, random.uniform(-16.0, 24.0), random.uniform(0.42, 0.88))
                        )
                alive_ws = []
                for ws in self.wind_streaks:
                    ws.x += ws.vx * dt
                    ws.y += ws.vy * dt
                    ws.life -= dt
                    if ws.life > 0.0 and -260.0 < ws.x < self.w + 260.0:
                        alive_ws.append(ws)
                self.wind_streaks = alive_ws

            def _calc_desired_particles(self, s: float) -> int:
                base = min(self.snow_density, 220 if self.accelerated else 440)
                if self.weather_mode == "sunny" and (s < 1.0 or s > 3.85):
                    return int(base * 0.08)
                if self.weather_mode == "stormy":
                    return min(440, int(max(base, 240) * 1.35))
                if s < 1.0 or s > 3.9:
                    return base
                elif 1.0 <= s < 1.85:
                    return int(base * 0.28)
                elif 1.85 <= s < 3.02:
                    return int(base * 0.20)
                return int(base * 0.34)

            def step(
                self,
                dt: float,
                mx: float,
                my: float,
                mvx: float,
                mvy: float,
                lmb_down: bool,
                lmb_pressed: bool,
                lmb_released: bool,
                rmb_down: bool,
                rmb_pressed: bool,
                win_list: list[dict],
            ):
                if self.paused:
                    return

                self.elapsed += dt
                self.accelerated = self.season_mode in ("cycle_fast", "cycle_ultra")

                # 1) Mevsim ve saat
                season_rate = 0.0
                if self.season_mode == "real_time":
                    self.season_pos = self._calc_realtime_season_pos()
                    self.day_hour = self._calc_realtime_hour()
                elif self.season_mode == "cycle_normal":
                    season_rate = 1.0 / 90.0
                    self.season_pos = (self.season_pos + dt * season_rate) % 4.0
                    self.day_hour = (self.day_hour + dt * 0.35) % 24.0
                elif self.season_mode == "cycle_fast":
                    season_rate = 1.0 / 25.0
                    self.season_pos = (self.season_pos + dt * season_rate) % 4.0
                    self.day_hour = 13.0 + math.sin(self.elapsed * 0.45) * 2.8
                elif self.season_mode == "cycle_ultra":
                    season_rate = 1.0 / 10.0
                    self.season_pos = (self.season_pos + dt * season_rate) % 4.0
                    self.day_hour = 13.5 + math.sin(self.elapsed * 0.65) * 2.2
                elif self.season_mode == "manual":
                    diff = (self.manual_target - self.season_pos) % 4.0
                    if diff > 2.0:
                        diff -= 4.0
                    if abs(diff) > 0.003:
                        step_amt = clamp(diff * 1.4, -0.24, 0.24) * dt
                        if abs(step_amt) < 0.04 * dt:
                            step_amt = math.copysign(min(abs(diff), 0.04 * dt), diff)
                        self.season_pos = (self.season_pos + step_amt) % 4.0
                        season_rate = abs(step_amt) / max(0.001, dt)
                    self.day_hour = self._calc_realtime_hour() if self.weather_mode != "night" else 22.5

                if self.weather_mode == "night":
                    self.day_hour = 22.5
                elif self.weather_mode == "sunny" and (self.day_hour < 8.5 or self.day_hour > 17.0):
                    self.day_hour = 13.0

                s = self.season_pos % 4.0
                cur_idx = int(s) % 4

                # 2) Güneş ve sıcaklık
                daylight = math.sin(clamp((self.day_hour - 6.0) / 13.0, 0.0, 1.0) * math.pi)
                if self.accelerated:
                    daylight = max(0.65, daylight)

                seasonal_sun = [0.22, 0.68, 0.96, 0.48]
                base_sun = lerp(seasonal_sun[cur_idx], seasonal_sun[(cur_idx + 1) % 4], s - int(s)) * daylight
                target_sun = (
                    1.0 if self.weather_mode == "sunny"
                    else (0.05 if self.weather_mode == "stormy"
                          else (0.0 if self.weather_mode == "night"
                                else clamp(base_sun + 0.14 * math.sin(self.elapsed * 0.25), 0.0, 1.0)))
                )
                self.sun_intensity = lerp(self.sun_intensity, target_sun, clamp(dt * 2.4, 0.0, 1.0))

                seasonal_temps = [-3.5, 15.5, 30.5, 11.5]
                raw_temp = lerp(seasonal_temps[cur_idx], seasonal_temps[(cur_idx + 1) % 4], s - int(s)) + (self.sun_intensity - 0.35) * 14.5
                if self.weather_mode == "sunny":
                    raw_temp = max(raw_temp, 11.5)
                elif self.weather_mode == "stormy" and s < 1.05:
                    raw_temp = min(raw_temp, -2.5)
                self.temperature = lerp(self.temperature, raw_temp, clamp(dt * 2.0, 0.0, 1.0))

                accel_mult = clamp(1.0 + season_rate * 26.0, 1.0, 6.5)

                # 3) Rüzgar
                self.gust_factor = self.wind_gust / 100.0
                gust_wave = (
                    math.sin(self.elapsed * 1.55) * 0.58 + math.sin(self.elapsed * 3.45) * 0.42
                ) * self.gust_factor * 115.0
                self.eff_wind = (self.wind_speed * 1.28 + gust_wave) * (1.35 if self.weather_mode == "stormy" else 1.0)
                self._step_wind_streaks(dt)

                # 4) Pencere üstü kar, fare kartopu/yığın etkileşimi, kar küreme araçları
                self.sync_windows(win_list, dt)
                self.handle_snow_mouse(dt, mx, my, mvx, mvy, lmb_down, lmb_pressed, lmb_released, rmb_down, rmb_pressed)
                self._step_snowplows(dt)
                self._step_cascade_snow(dt)
                self._step_snow_stacks(dt, accel_mult)

                # 5) 6 Evreli Doğa Döngüsü
                self._step_nature_lifecycle(dt, s, accel_mult)

                # 6) Kar erimesi
                if self.temperature > 1.0 or self.sun_intensity > 0.42:
                    melt_speed = (
                        max(0.0, self.temperature - 0.8) * 0.24 + max(0.0, self.sun_intensity - 0.38) * 2.1
                    ) * accel_mult * dt
                    for i in range(len(self.snow_bins)):
                        if self.snow_bins[i] > 0.01:
                            self.snow_bins[i] = max(0.0, self.snow_bins[i] - melt_speed * (0.78 + 0.44 * math.sin(i * 0.37)))
                    for sh in self.sorted_shelves:
                        for i in range(len(sh.bins)):
                            if sh.bins[i] > 0.01:
                                sh.bins[i] = max(0.0, sh.bins[i] - melt_speed * 1.15)

                # Hafif doğal kar gevşemesi (düz tabakaya dönüştürmeden yumuşak tepecikler korur)
                if len(self.snow_bins) > 2:
                    sm = self.snow_bins[:]
                    for i in range(1, len(self.snow_bins) - 1):
                        sm[i] = (self.snow_bins[i - 1] * 0.12 + self.snow_bins[i] * 0.76 + self.snow_bins[i + 1] * 0.12)
                    self.snow_bins = sm

                for fl in list(self.fallen_leaves):
                    if abs(self.eff_wind) > 65.0:
                        fl.x += self.eff_wind * 0.28 * dt
                    if s < 0.95 or (1.15 < s < 2.95):
                        fl.life -= dt * 0.28 * accel_mult
                    if fl.life <= 0.0 or fl.x < -30.0 or fl.x > self.w + 30.0:
                        self.fallen_leaves.remove(fl)

                # 7) Atmosfer parçacıkları
                desired_active = self._calc_desired_particles(s)
                cur_ambient = sum(1 for p in self.pool if p.active and p.kind != "drop")
                spawn_budget = 8
                while cur_ambient < desired_active and spawn_budget > 0:
                    fp = self._get_free_particle()
                    if fp is None:
                        break
                    self._spawn_ambient_particle(fp, random_y=False)
                    cur_ambient += 1
                    spawn_budget -= 1

                self._step_particles(dt, self.eff_wind, mx, my, mvx, mvy, cur_ambient > desired_active, accel_mult)

            def _step_particles(
                self,
                dt: float,
                eff_wind: float,
                mx: float,
                my: float,
                mvx: float,
                mvy: float,
                trim_excess: bool,
                accel_mult: float,
            ):
                n_bins = len(self.snow_bins)
                max_g = self.max_ground_snow_px
                for p in self.pool:
                    if not p.active:
                        continue

                    if self.mouse_wind and p.kind != "drop":
                        dx = p.x - mx
                        dy = p.y - my
                        dist_sq = dx * dx + dy * dy
                        if 1.0 < dist_sq < 13225.0:
                            dist = math.sqrt(dist_sq)
                            f = (1.0 - dist / 115.0) ** 1.5
                            p.push_vx += (mvx * 0.38 + (dx / dist) * 165.0) * f * dt * 7.5
                            p.push_vy += (mvy * 0.22 + (dy / dist) * 90.0) * f * dt * 7.5

                    decay = max(0.0, 1.0 - 3.0 * dt)
                    p.push_vx *= decay
                    p.push_vy *= decay

                    if p.kind == "drop":
                        p.vy += 680.0 * dt
                        p.x += (p.vx + eff_wind * 0.14) * dt
                        p.y += p.vy * dt
                        if p.y >= self.ground_y:
                            p.active = False
                        continue

                    if p.kind == "mote":
                        p.life -= dt
                        if p.life <= 0.0:
                            p.active = False
                            continue
                        p.x += (p.vx + math.sin(self.elapsed * p.freq + p.phase) * 16.0 + eff_wind * 0.32 + p.push_vx) * dt
                        p.y += (p.vy + math.cos(self.elapsed * p.freq * 0.8 + p.phase) * 12.0 + p.push_vy) * dt
                        if p.x < -20.0 or p.x > self.w + 20.0 or p.y < 0.0 or p.y > self.ground_y:
                            p.active = False
                        continue

                    gust_turb = 1.0 + self.gust_factor * 1.35
                    flutter = math.sin(self.elapsed * p.freq + p.phase) * (18.0 if p.kind == "snow" else 36.0) * gust_turb
                    w_scale = (0.68 + p.layer * 0.34) if p.kind == "snow" else 1.10
                    vx = p.vx + flutter + eff_wind * w_scale + p.push_vx
                    vy = max(12.0, p.vy + p.push_vy)

                    if p.kind == "snow" and (self.sun_intensity > 0.65 or self.temperature > 6.5):
                        p.alpha -= dt * 95.0 * accel_mult
                        if p.alpha <= 15.0:
                            p.active = False
                            continue

                    prev_y = p.y
                    p.x += vx * dt
                    p.y += vy * dt
                    p.angle = (p.angle + (p.spin + vx * 0.22) * dt) % 360.0

                    if p.x < -40.0:
                        p.x = self.w + 35.0
                    elif p.x > self.w + 40.0:
                        p.x = -35.0

                    # Pencere üstünde organik kar birikimi + yan kenarlardan kayma (pencere içine girmez!)
                    hit_shelf = False
                    for sh in self.sorted_shelves:
                        if p.kind == "snow" and self.temperature <= 2.2 and self.weather_mode != "sunny":
                            if sh.x <= p.x <= sh.x + sh.w:
                                idx = int(clamp((p.x - sh.x) / sh.BIN_W, 0, len(sh.bins) - 1))
                                shelf_top = sh.y + sh.bounce_offset - sh.bins[idx]
                                if prev_y <= shelf_top + 7.0 and p.y >= shelf_top:
                                    if not self._is_point_occluded_above(p.x, sh.y, sh.z):
                                        dep = (0.30 + p.layer * 0.14) * sh.drift_bias[idx] * min(3.0, accel_mult)
                                        for off, wf in ((0, 1.0), (-1, 0.48), (1, 0.48)):
                                            ii = idx + off
                                            if 0 <= ii < len(sh.bins):
                                                cur = sh.bins[ii]
                                                sh.bins[ii] = min(28.0, cur + dep * wf * max(0.0, 1.0 - cur / 28.0))
                                        hit_shelf = True
                                        break
                        if (sh.y + 3.0) < p.y < (sh.y + sh.h - 2.0) and sh.x <= p.x <= (sh.x + sh.w):
                            dist_l = p.x - sh.x
                            dist_r = (sh.x + sh.w) - p.x
                            if dist_l < 28.0 or dist_r < 28.0:
                                if dist_l <= dist_r:
                                    p.x = sh.x - 2.0
                                    p.push_vx = min(p.push_vx, -20.0)
                                else:
                                    p.x = sh.x + sh.w + 2.0
                                    p.push_vx = max(p.push_vx, 20.0)
                                break
                    if hit_shelf:
                        if trim_excess:
                            p.active = False
                        else:
                            self._spawn_ambient_particle(p, random_y=False)
                        continue

                    # Zemin çarpışması (organik tepecikli kar birikimi)
                    b_idx = int(p.x / self.BIN_W)
                    sh_g = self.snow_bins[b_idx] if 0 <= b_idx < n_bins else 0.0
                    if p.y >= self.ground_y - sh_g:
                        if p.kind == "snow" and self.temperature <= 2.2 and self.weather_mode != "sunny":
                            if 0 <= b_idx < n_bins:
                                dep = (0.34 + p.layer * 0.18) * self.ground_drift_profile[b_idx] * min(3.0, accel_mult)
                                for off, wf in ((0, 1.0), (-1, 0.52), (1, 0.52), (-2, 0.20), (2, 0.20)):
                                    ii = b_idx + off
                                    if 0 <= ii < n_bins:
                                        cur = self.snow_bins[ii]
                                        self.snow_bins[ii] = min(max_g, cur + dep * wf * max(0.05, 1.0 - cur / max_g))
                        elif p.kind == "leaf" and len(self.fallen_leaves) < 120 and 0.0 <= p.x <= self.w:
                            self.fallen_leaves.append(
                                FallenLeaf(p.x, random.uniform(-2.5, 1.5), p.color_idx, p.size, random.uniform(-35.0, 35.0))
                            )

                        if trim_excess:
                            p.active = False
                        else:
                            self._spawn_ambient_particle(p, random_y=False)
                    elif p.y > self.h + 40.0:
                        p.active = False

        # --------------------------------------------------------------------
        # YÜKSEK PERFORMANSLI SPRITE ÖNBELLEKLİ SAHNE ÇİZİCİ
        # --------------------------------------------------------------------
        class SceneRenderer:
            """
            Tüm kar taneleri, 5 taç yapraklı bahar çiçekleri ve yapraklar QPixmap olarak önbelleğe alınır.
            """

            def __init__(self):
                self.snow_sprites = self._build_snow_sprites()
                self.blossom_sprites = self._build_blossom_sprites()
                self.green_leaf_sprites = self._build_leaf_sprites(SUMMER_GREENS)
                self.autumn_leaf_sprites = self._build_leaf_sprites(AUTUMN_PALETTE)
                self.bud_sprite = self._build_bud_sprite()
                self._user_wp_pixmap: QPixmap | None = None
                self._user_wp_path: str = ""
                self._user_wp_scaled: QPixmap | None = None
                self._user_wp_scaled_size: tuple[int, int] = (0, 0)

            def get_user_wallpaper_pixmap(self, preferred_path: str = "", target_w: int = 0, target_h: int = 0) -> QPixmap | None:
                path = preferred_path.strip() if preferred_path and os.path.exists(preferred_path) else get_current_windows_wallpaper_path()
                if path and path != self._user_wp_path:
                    pm = QPixmap(path)
                    if not pm.isNull():
                        self._user_wp_pixmap = pm
                        self._user_wp_path = path
                        self._user_wp_scaled = None
                        self._user_wp_scaled_size = (0, 0)
                if self._user_wp_pixmap is None or self._user_wp_pixmap.isNull():
                    return None
                if target_w > 0 and target_h > 0:
                    if self._user_wp_scaled is None or self._user_wp_scaled_size != (target_w, target_h):
                        self._user_wp_scaled = self._user_wp_pixmap.scaled(
                            target_w,
                            target_h,
                            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                            Qt.TransformationMode.SmoothTransformation,
                        )
                        self._user_wp_scaled_size = (target_w, target_h)
                    return self._user_wp_scaled
                return self._user_wp_pixmap

            def _build_snow_sprites(self) -> dict:
                sprites = {}
                for (layer, var), rad, alpha in [
                    ((0, 0), 2.3, 185),
                    ((0, 1), 3.0, 205),
                    ((1, 0), 4.1, 225),
                    ((1, 1), 5.0, 240),
                ]:
                    sz = int(math.ceil(rad * 3.2)) + 4
                    pm = QPixmap(sz, sz)
                    pm.fill(Qt.GlobalColor.transparent)
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    c = sz * 0.5
                    g = QRadialGradient(QPointF(c, c), max(1.0, rad * 1.4))
                    g.setColorAt(0.0, rgba(255, 255, 255, alpha))
                    g.setColorAt(0.55, rgba(232, 245, 255, alpha * 0.65))
                    g.setColorAt(1.0, rgba(210, 232, 255, 0))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(g))
                    p.drawEllipse(QPointF(c, c), rad * 1.35, rad * 1.35)
                    p.end()
                    sprites[(layer, var)] = pm

                for var, rad in ((0, 7.2), (1, 9.0)):
                    sz = int(math.ceil(rad * 3.0)) + 6
                    pm = QPixmap(sz, sz)
                    pm.fill(Qt.GlobalColor.transparent)
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    c = sz * 0.5
                    g = QRadialGradient(QPointF(c, c), max(1.0, rad * 1.25))
                    g.setColorAt(0.0, rgba(255, 255, 255, 155))
                    g.setColorAt(1.0, rgba(210, 235, 255, 0))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(g))
                    p.drawEllipse(QPointF(c, c), rad * 1.25, rad * 1.25)

                    pen = QPen(rgba(255, 255, 255, 235), 1.35)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    p.setPen(pen)
                    for i in range(6):
                        ang = i * (math.pi / 3.0)
                        p.drawLine(QPointF(c, c), QPointF(c + math.cos(ang) * rad, c + math.sin(ang) * rad))
                        bx, by = c + math.cos(ang) * rad * 0.58, c + math.sin(ang) * rad * 0.58
                        for sd in (-1, 1):
                            ta = ang + sd * (math.pi / 4.2)
                            p.drawLine(QPointF(bx, by), QPointF(bx + math.cos(ta) * rad * 0.34, by + math.sin(ta) * rad * 0.34))
                    p.end()
                    sprites[(2, var)] = pm
                return sprites

            def _build_blossom_sprites(self) -> list[QPixmap]:
                res = []
                sz = 24
                c = sz * 0.5
                pr = 5.4
                for rgb in SPRING_BLOSSOMS:
                    pm = QPixmap(sz, sz)
                    pm.fill(Qt.GlobalColor.transparent)
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(rgba(*rgb, 240))
                    for k in range(5):
                        ka = k * (math.tau / 5.0)
                        p.drawEllipse(QPointF(c + math.cos(ka) * pr * 0.78, c + math.sin(ka) * pr * 0.78), pr * 0.68, pr * 0.68)
                    p.setBrush(rgba(255, 222, 88, 248))
                    p.drawEllipse(QPointF(c, c), pr * 0.38, pr * 0.38)
                    p.end()
                    res.append(pm)
                return res

            def _build_leaf_sprites(self, palette: list[tuple]) -> list[QPixmap]:
                res = []
                sz = 22
                c = sz * 0.5
                r = 8.5
                for rgb in palette:
                    pm = QPixmap(sz, sz)
                    pm.fill(Qt.GlobalColor.transparent)
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(rgba(*rgb, 236))
                    lp = QPainterPath()
                    lp.moveTo(c - r * 0.85, c)
                    lp.quadTo(c, c - r * 0.68, c + r * 0.95, c)
                    lp.quadTo(c, c + r * 0.68, c - r * 0.85, c)
                    p.drawPath(lp)
                    p.end()
                    res.append(pm)
                return res

            def _build_bud_sprite(self) -> QPixmap:
                pm = QPixmap(14, 14)
                pm.fill(Qt.GlobalColor.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(rgba(148, 216, 104, 238))
                p.drawEllipse(QPointF(7.0, 7.0), 4.5, 3.2)
                p.end()
                return pm

            def render_wallpaper_image(self, sim: SeasonSimulation, w: int, h: int) -> QImage:
                img = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
                img.fill(Qt.GlobalColor.black)
                p = QPainter(img)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
                self.paint_scene(p, sim, float(w), float(h), float(h) - 18.0, full_backdrop=True)
                p.end()
                return img

            def paint_scene(
                self,
                painter: QPainter,
                sim: SeasonSimulation,
                w: float,
                h: float,
                ground_y: float,
                full_backdrop: bool = False,
            ):
                s = sim.season_pos % 4.0
                idx = int(s) % 4
                frac = s - int(s)
                day_t = math.sin(clamp((sim.day_hour - 5.8) / 13.4, 0.0, 1.0) * math.pi)
                if sim.accelerated:
                    day_t = max(0.72, day_t)

                sx = w / max(1.0, sim.w)
                sy = ground_y / max(1.0, sim.ground_y)

                # Masaüstü katmanında açık klasör/dosya pencerelerinin İÇ KISIMLARINI maskele
                outside_windows_region = None
                if not full_backdrop and (sim.sorted_shelves or sim.panel_rect is not None):
                    reg = QRegion(QRect(0, 0, int(w) + 2, int(h) + 2))
                    for sh in sim.sorted_shelves:
                        rw = int(sh.w) - 2
                        rh = int(sh.h) - 2
                        if rw > 0 and rh > 0:
                            reg = reg.subtracted(QRegion(QRect(int(sh.x) + 1, int(sh.y) + 2, rw, rh)))
                    if sim.panel_rect is not None:
                        px, py, pw, ph = sim.panel_rect
                        if pw > 0 and ph > 0:
                            reg = reg.subtracted(QRegion(QRect(int(px), int(py), int(pw), int(ph))))
                    outside_windows_region = reg

                # 1) Tam arka plan modu: Gömülü sahne veya seçilen/mevcut masaüstü resmi
                if full_backdrop:
                    drew_user_wp = False
                    if not sim.use_embedded_backdrop and (sim.keep_user_wallpaper or sim.custom_wallpaper_path):
                        scaled = self.get_user_wallpaper_pixmap(sim.custom_wallpaper_path, int(w), int(h))
                        if scaled is not None and not scaled.isNull():
                            ox = (w - scaled.width()) * 0.5
                            oy = (h - scaled.height()) * 0.5
                            painter.drawPixmap(QPointF(ox, oy), scaled)
                            drew_user_wp = True

                    if not drew_user_wp:
                        sky_tops = [(38, 62, 98), (74, 146, 218), (36, 126, 224), (78, 108, 162)]
                        sky_bots = [(178, 202, 228), (218, 238, 250), (195, 232, 255), (242, 188, 138)]
                        top_c = mix_rgb((12, 18, 36), mix_rgb(sky_tops[idx], sky_tops[(idx + 1) % 4], frac), day_t)
                        bot_c = mix_rgb((28, 42, 72), mix_rgb(sky_bots[idx], sky_bots[(idx + 1) % 4], frac), day_t)
                        sky_grad = QLinearGradient(0.0, 0.0, 0.0, ground_y)
                        sky_grad.setColorAt(0.0, rgba(*top_c))
                        sky_grad.setColorAt(1.0, rgba(*bot_c))
                        painter.fillRect(QRectF(0.0, 0.0, w, h), QBrush(sky_grad))

                        if day_t < 0.35:
                            star_alpha = (1.0 - day_t / 0.35) * 210.0
                            rng_st = random.Random(901)
                            painter.setPen(Qt.PenStyle.NoPen)
                            for _ in range(60):
                                painter.setBrush(rgba(255, 255, 255, star_alpha * rng_st.uniform(0.5, 1.0)))
                                sr = rng_st.uniform(0.9, 2.0)
                                painter.drawEllipse(QPointF(rng_st.uniform(20.0, w - 20.0), rng_st.uniform(15.0, ground_y * 0.62)), sr, sr)

                        hill_cols = [(148, 172, 198), (92, 152, 112), (68, 136, 92), (146, 104, 78)]
                        hc = mix_rgb((24, 34, 52), mix_rgb(hill_cols[idx], hill_cols[(idx + 1) % 4], frac), max(0.22, day_t))
                        far_hill = QPainterPath()
                        far_hill.moveTo(0.0, h)
                        far_hill.lineTo(0.0, ground_y - h * 0.16)
                        far_hill.quadTo(w * 0.28, ground_y - h * 0.28, w * 0.56, ground_y - h * 0.14)
                        far_hill.quadTo(w * 0.82, ground_y - h * 0.04, w, ground_y - h * 0.19)
                        far_hill.lineTo(w, h)
                        far_hill.closeSubpath()
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(hc[0] * 0.82, hc[1] * 0.86, hc[2] * 0.94, 215))
                        painter.drawPath(far_hill)

                # Açık pencere içlerinden tüm arka plan efektlerini ve kar tanelerini maskele
                if outside_windows_region is not None:
                    painter.save()
                    painter.setClipRegion(outside_windows_region)

                # 2) Güneş parıltısı
                if sim.sun_intensity > 0.16:
                    sun_prog = 0.72 if sim.accelerated else clamp((sim.day_hour - 6.0) / 12.5, 0.12, 0.88)
                    sun_x = lerp(w * 0.16, w * 0.82, sun_prog)
                    sun_y = lerp(h * 0.26, h * 0.11, math.sin(sun_prog * math.pi))
                    s_alpha = sim.sun_intensity * (240.0 if full_backdrop else 185.0)
                    glow_r = 92.0 + sim.sun_intensity * 32.0
                    sg = QRadialGradient(QPointF(sun_x, sun_y), glow_r)
                    sg.setColorAt(0.0, rgba(255, 252, 225, s_alpha))
                    sg.setColorAt(0.35, rgba(255, 224, 132, s_alpha * 0.6))
                    sg.setColorAt(1.0, rgba(255, 200, 90, 0))
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QBrush(sg))
                    painter.drawEllipse(QPointF(sun_x, sun_y), glow_r, glow_r)

                # 3) Doğa Sahnesi
                if sim.show_scenery or full_backdrop:
                    self._draw_meadow(painter, sim, w, ground_y, s)
                    painter.save()
                    if full_backdrop and (abs(sx - 1.0) > 0.01 or abs(sy - 1.0) > 0.01):
                        painter.scale(sx, sy)

                    for at in sim.anchor_trees:
                        self._draw_tree_11slice(painter, at.root)
                    for pl in sim.plants:
                        self._draw_lifecycle_plant(painter, sim, pl)
                    for fm in sim.farmers:
                        self._draw_sowing_farmer(painter, fm, sim.ground_y)
                    for arc in sim.seed_arcs:
                        self._draw_seed_arc(painter, arc)
                    painter.restore()

                    for fl in sim.fallen_leaves:
                        pm = self.autumn_leaf_sprites[fl.color_idx % len(self.autumn_leaf_sprites)]
                        painter.setOpacity(clamp(fl.life, 0.0, 1.0))
                        painter.drawPixmap(QPointF(fl.x * sx - 10.0, ground_y + fl.y_off - 10.0), pm)
                    painter.setOpacity(1.0)

                # 4) Zemin Kar Örtüsü (Doğal Tepecikli)
                if len(sim.snow_bins) > 2:
                    max_sh = max(sim.snow_bins)
                    if max_sh > 0.4:
                        path = QPainterPath()
                        bw = w / max(1, len(sim.snow_bins) - 1)
                        path.moveTo(0.0, ground_y + 4.0)
                        path.lineTo(0.0, ground_y - sim.snow_bins[0])
                        for i in range(len(sim.snow_bins) - 1):
                            x1, y1 = i * bw, ground_y - sim.snow_bins[i]
                            x2, y2 = (i + 1) * bw, ground_y - sim.snow_bins[i + 1]
                            path.quadTo(x1, y1, (x1 + x2) * 0.5, (y1 + y2) * 0.5)
                        path.lineTo(w, ground_y + 4.0)
                        path.closeSubpath()

                        sg = QLinearGradient(0.0, ground_y - max_sh, 0.0, ground_y + 4.0)
                        sg.setColorAt(0.0, rgba(255, 255, 255, 250))
                        sg.setColorAt(0.55, rgba(230, 243, 255, 240))
                        sg.setColorAt(1.0, rgba(188, 214, 244, 228))
                        painter.setPen(QPen(rgba(215, 232, 250, 200), 1.3))
                        painter.setBrush(QBrush(sg))
                        painter.drawPath(path)

                # 5) Fırtına Rüzgar Çizgileri
                for ws in sim.wind_streaks:
                    al = clamp((ws.life / max(0.05, ws.max_life)) * 135.0, 0.0, 145.0)
                    w_dir = 1.0 if ws.vx >= 0 else -1.0
                    x1, y1 = ws.x * sx, ws.y * sy
                    x2, y2 = (ws.x - w_dir * ws.length) * sx, (ws.y - ws.vy * 0.12) * sy
                    pen_w = QPen(rgba(235, 248, 255, al), 1.8)
                    pen_w.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen_w)
                    painter.drawLine(QPointF(x1, y1), QPointF(x2, y2))

                # 6) Atmosfer Parçacıkları (Açık klasör/dosya pencerelerinin içine girmez!)
                for p in sim.pool:
                    if not p.active:
                        continue
                    px, py = p.x * sx, p.y * sy
                    if p.kind == "snow":
                        pm = self.snow_sprites[(p.layer, p.variant)]
                        hw = pm.width() * 0.5
                        painter.drawPixmap(QPointF(px - hw, py - hw), pm)
                    elif p.kind == "petal":
                        pm = self.blossom_sprites[p.color_idx % len(self.blossom_sprites)]
                        painter.drawPixmap(QPointF(px - 10.0, py - 10.0), pm)
                    elif p.kind == "leaf":
                        pm = self.autumn_leaf_sprites[p.color_idx % len(self.autumn_leaf_sprites)]
                        painter.drawPixmap(QPointF(px - 10.0, py - 10.0), pm)
                    elif p.kind == "mote":
                        pulse = math.sin((1.0 - p.life / max(0.1, p.max_life)) * math.pi)
                        painter.setPen(Qt.PenStyle.NoPen)
                        c = (195, 255, 110) if p.color_idx == 1 else (255, 238, 165)
                        painter.setBrush(rgba(*c, p.alpha * pulse))
                        painter.drawEllipse(QPointF(px, py), p.size, p.size)
                    elif p.kind == "drop":
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(190, 232, 255, 220))
                        painter.drawEllipse(QPointF(px, py), p.size * 0.55, p.size * 1.3)

                if not full_backdrop:
                    painter.setPen(Qt.PenStyle.NoPen)
                    for cp in sim.cascade_snow:
                        if cp.is_sparkle:
                            painter.setBrush(rgba(255, 255, 255, cp.alpha))
                        else:
                            painter.setBrush(rgba(246, 252, 255, cp.alpha))
                        painter.drawEllipse(QPointF(cp.x, cp.y), cp.size, cp.size * 0.88)

                if outside_windows_region is not None:
                    painter.restore()

                # 7) Açık Klasör / Dosya Pencere Üstü Kar Birikintileri (pencere üstünde yalnızca kar birikintisi!)
                if not full_backdrop:
                    self._draw_window_snow_shelves(painter, sim)

                # 8) Kartopu / Kardan Figür Yığınları ve Kar Küreme Araçları (yalnızca masaüstü tabanında)
                painter.save()
                if full_backdrop and (abs(sx - 1.0) > 0.01 or abs(sy - 1.0) > 0.01):
                    painter.scale(sx, sy)

                for st in sim.snow_stacks:
                    if st.shelf_hwnd > 0:
                        continue
                    self._draw_snow_stack(painter, st, sim.elapsed, sim.pack_fx_phase)

                for pl in sim.plows:
                    if full_backdrop and pl.shelf_hwnd > 0:
                        continue
                    self._draw_snowplow(painter, pl)
                painter.restore()

            def _draw_window_snow_shelves(self, painter: QPainter, sim: SeasonSimulation):
                """Dosya penceresi üst kenarına yumuşak yuvarlatılmış köşelerle oturan kar birikintisi."""
                for sh in reversed(sim.sorted_shelves):
                    n = len(sh.bins)
                    if n < 3:
                        continue
                    max_b = max(sh.bins)
                    if max_b < 0.5:
                        continue
                    base_y = sh.y + sh.bounce_offset
                    inset = min(10.0, sh.w * 0.04)
                    usable_w = max(8.0, sh.w - inset * 2.0)
                    bw = usable_w / max(1, n - 1)

                    tapered = []
                    for i, val in enumerate(sh.bins):
                        if i == 0 or i == n - 1:
                            tapered.append(0.0)
                        elif i == 1 or i == n - 2:
                            tapered.append(val * 0.55)
                        else:
                            tapered.append(val)

                    path = QPainterPath()
                    path.moveTo(sh.x + inset, base_y + 1.0)
                    for i in range(n - 1):
                        x1, y1 = sh.x + inset + i * bw, base_y - tapered[i]
                        x2, y2 = sh.x + inset + (i + 1) * bw, base_y - tapered[i + 1]
                        path.quadTo(x1, y1, (x1 + x2) * 0.5, (y1 + y2) * 0.5)
                    path.lineTo(sh.x + sh.w - inset, base_y + 1.0)
                    path.closeSubpath()

                    sg = QLinearGradient(0.0, base_y - max_b, 0.0, base_y + 2.0)
                    sg.setColorAt(0.0, rgba(255, 255, 255, 252))
                    sg.setColorAt(0.65, rgba(228, 242, 255, 242))
                    sg.setColorAt(1.0, rgba(186, 212, 244, 224))
                    painter.setPen(QPen(rgba(208, 228, 248, 200), 1.1))
                    painter.setBrush(QBrush(sg))
                    painter.drawPath(path)

            def _draw_snow_stack(self, painter: QPainter, st: SnowStack, elapsed: float, pack_phase: float):
                centers = st.ball_centers()
                if not centers:
                    return

                sy = st.squash_y
                if st.pop_anim < 1.0:
                    sy *= 1.0 + math.sin(st.pop_anim * math.pi) * 0.22
                sx = 1.0 / max(0.75, math.sqrt(sy))

                painter.save()
                painter.translate(st.x, st.y)
                painter.scale(sx, sy)
                painter.translate(-st.x, -st.y)

                for idx, (cx, cy, r) in enumerate(centers):
                    g = QRadialGradient(QPointF(cx - r * 0.3, cy - r * 0.35), r * 1.4)
                    g.setColorAt(0.0, rgba(255, 255, 255, 252))
                    g.setColorAt(0.7, rgba(232, 244, 255, 248))
                    g.setColorAt(1.0, rgba(180, 206, 236, 236))
                    painter.setPen(QPen(rgba(182, 208, 234, 190), 1.1))
                    painter.setBrush(QBrush(g))
                    painter.drawEllipse(QPointF(cx, cy), r, r * 0.96)

                    if len(centers) == 1:
                        painter.save()
                        painter.translate(cx, cy)
                        painter.rotate(st.angle)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(198, 220, 244, 160))
                        painter.drawEllipse(QPointF(r * 0.35, -r * 0.12), r * 0.17, r * 0.13)
                        painter.drawEllipse(QPointF(-r * 0.25, r * 0.30), r * 0.14, r * 0.14)
                        painter.restore()

                if st.grabbed or st.being_packed:
                    top_cx, top_cy, top_r = centers[-1]
                    ring_r = top_r + 5.0 + math.sin(pack_phase) * 2.0
                    painter.setPen(QPen(rgba(125, 211, 252, 210), 1.8, Qt.PenStyle.DashLine))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawEllipse(QPointF(top_cx, top_cy), ring_r, ring_r)

                if len(centers) >= 3 and st.scenario is not None:
                    (_, y_bot, r_bot) = centers[-3]
                    (_, y_mid, r_mid) = centers[-2]
                    (hx, y_head, r_head) = centers[-1]

                    painter.save()
                    if st.scenario == "snowwoman":
                        frill = QPainterPath()
                        fy = y_bot - r_bot * 0.12
                        frill.moveTo(hx - r_bot * 1.12, fy + r_bot * 0.42)
                        for i in range(6):
                            x1 = lerp(hx - r_bot * 1.12, hx + r_bot * 1.12, i / 6.0)
                            x2 = lerp(hx - r_bot * 1.12, hx + r_bot * 1.12, (i + 1) / 6.0)
                            frill.quadTo((x1 + x2) * 0.5, fy + r_bot * 0.72, x2, fy + r_bot * 0.42)
                        frill.lineTo(hx + r_mid * 0.90, y_mid + r_mid * 0.45)
                        frill.lineTo(hx - r_mid * 0.90, y_mid + r_mid * 0.45)
                        frill.closeSubpath()
                        painter.setPen(QPen(rgba(195, 220, 246, 210), 1.2))
                        painter.setBrush(rgba(246, 252, 255, 245))
                        painter.drawPath(frill)

                    arm_pen = QPen(rgba(96, 66, 46, 245), max(2.0, r_mid * 0.16))
                    arm_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(arm_pen)
                    l_hand = QPointF(hx - r_mid * 1.85, y_mid - r_mid * 0.35)
                    r_hand = QPointF(hx + r_mid * 1.85, y_mid - r_mid * 0.45)
                    painter.drawLine(QPointF(hx - r_mid * 0.85, y_mid - 1.0), l_hand)
                    painter.drawLine(QPointF(hx + r_mid * 0.85, y_mid - 1.0), r_hand)

                    if st.scenario == "snowman":
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(*st.accent_rgb, 248))
                        painter.drawEllipse(l_hand, 4.0, 3.5)
                        painter.drawEllipse(r_hand, 4.0, 3.5)
                    elif st.scenario == "snowchild":
                        painter.setPen(QPen(rgba(110, 78, 52, 250), 2.0))
                        ft = QPointF(r_hand.x() + 2.0, r_hand.y() - 24.0)
                        painter.drawLine(QPointF(r_hand.x(), r_hand.y() + 3.0), ft)
                        wave = math.sin(elapsed * 6.5 + hx * 0.1) * 3.0
                        fp = QPainterPath()
                        fp.moveTo(ft)
                        fp.quadTo(ft.x() + 9.0, ft.y() + 3.0 + wave, ft.x() + 18.0, ft.y() + 5.0 - wave * 0.5)
                        fp.lineTo(ft.x() + 2.0, ft.y() + 12.0)
                        fp.closeSubpath()
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(*st.accent_rgb, 248))
                        painter.drawPath(fp)

                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(rgba(36, 40, 48, 240))
                    for dy in (-0.25, 0.15, 0.52):
                        painter.drawEllipse(QPointF(hx, y_mid + r_mid * dy), 1.9, 1.9)

                    neck_y = y_head + r_head * 0.78
                    painter.setBrush(rgba(*st.accent_rgb, 248))
                    painter.drawRoundedRect(QRectF(hx - r_head * 0.92, neck_y - 3.0, r_head * 1.84, 5.8), 2.6, 2.6)
                    tail_x = hx + 3.5 * st.facing
                    painter.drawRoundedRect(QRectF(tail_x, neck_y + 1.0, 5.5, 14.0), 2.2, 2.2)
                    if st.scenario == "snowwoman":
                        painter.setBrush(rgba(*st.secondary_rgb, 245))
                        for sx_i in (-6.0, 0.0, 6.0):
                            painter.drawRect(QRectF(hx + sx_i - 1.0, neck_y - 3.0, 2.0, 5.8))
                        for sy_i in (4.0, 9.0):
                            painter.drawRect(QRectF(tail_x, neck_y + sy_i, 5.5, 2.0))

                    eye_y = y_head - r_head * 0.22
                    if st.scenario == "snowchild":
                        painter.setBrush(rgba(28, 32, 42, 250))
                        painter.drawEllipse(QPointF(hx - r_head * 0.34, eye_y), 2.5, 2.7)
                        painter.drawEllipse(QPointF(hx + r_head * 0.34, eye_y), 2.5, 2.7)
                        painter.setBrush(rgba(255, 255, 255, 250))
                        painter.drawEllipse(QPointF(hx - r_head * 0.27, eye_y - 0.9), 0.95, 0.95)
                        painter.drawEllipse(QPointF(hx + r_head * 0.41, eye_y - 0.9), 0.95, 0.95)
                    else:
                        painter.setBrush(rgba(30, 34, 42, 250))
                        painter.drawEllipse(QPointF(hx - r_head * 0.32, eye_y), 1.7, 1.7)
                        painter.drawEllipse(QPointF(hx + r_head * 0.32, eye_y), 1.7, 1.7)

                    if st.scenario == "snowwoman":
                        painter.setPen(QPen(rgba(35, 35, 45, 240), 1.0))
                        for ex, sd in ((hx - r_head * 0.32, -1), (hx + r_head * 0.32, 1)):
                            painter.drawLine(QPointF(ex + sd * 1.2, eye_y - 1.2), QPointF(ex + sd * 3.0, eye_y - 2.8))
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(255, 132, 162, 135))
                        painter.drawEllipse(QPointF(hx - r_head * 0.55, y_head + 1.0), 2.6, 1.7)
                        painter.drawEllipse(QPointF(hx + r_head * 0.55, y_head + 1.0), 2.6, 1.7)

                    nose = QPolygonF(
                        [
                            QPointF(hx, y_head - 0.6),
                            QPointF(hx + r_head * 0.85 * st.facing, y_head + 1.1),
                            QPointF(hx, y_head + 2.2),
                        ]
                    )
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(rgba(246, 132, 34, 250))
                    painter.drawPolygon(nose)

                    if st.scenario == "snowman":
                        hat = QPainterPath()
                        hat.moveTo(hx - r_head * 0.96, y_head - r_head * 0.42)
                        hat.quadTo(hx, y_head - r_head * 2.0, hx + r_head * 0.96, y_head - r_head * 0.42)
                        hat.closeSubpath()
                        painter.setBrush(rgba(*st.accent_rgb, 248))
                        painter.drawPath(hat)
                        painter.setBrush(rgba(248, 250, 255, 250))
                        painter.drawRoundedRect(QRectF(hx - r_head * 1.02, y_head - r_head * 0.62, r_head * 2.04, 3.8), 1.8, 1.8)
                        painter.drawEllipse(QPointF(hx, y_head - r_head * 1.42), 3.8, 3.8)
                    elif st.scenario == "snowwoman":
                        painter.setPen(QPen(rgba(*st.accent_rgb, 248), 2.8))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawArc(QRectF(hx - r_head * 1.05, y_head - r_head * 1.12, r_head * 2.1, r_head * 1.85), 10 * 16, 160 * 16)
                        painter.setPen(Qt.PenStyle.NoPen)
                        painter.setBrush(rgba(*st.accent_rgb, 250))
                        painter.drawEllipse(QPointF(hx - r_head * 1.04, y_head - 1.2), 3.8, 4.8)
                        painter.drawEllipse(QPointF(hx + r_head * 1.04, y_head - 1.2), 3.8, 4.8)
                        bx, by = hx + r_head * 0.52, y_head - r_head * 0.94
                        painter.setBrush(rgba(255, 118, 168, 250))
                        painter.drawPolygon(QPolygonF([QPointF(bx, by), QPointF(bx - 5.5, by - 3.5), QPointF(bx - 5.5, by + 3.0)]))
                        painter.drawPolygon(QPolygonF([QPointF(bx, by), QPointF(bx + 5.5, by - 3.5), QPointF(bx + 5.5, by + 3.0)]))
                        painter.setBrush(rgba(255, 224, 110, 250))
                        painter.drawEllipse(QPointF(bx, by), 1.9, 1.9)
                    elif st.scenario == "snowchild":
                        hat = QPainterPath()
                        hat.moveTo(hx - r_head * 1.0, y_head - r_head * 0.40)
                        hat.quadTo(hx, y_head - r_head * 1.95, hx + r_head * 1.0, y_head - r_head * 0.40)
                        hat.closeSubpath()
                        painter.setBrush(rgba(*st.accent_rgb, 250))
                        painter.drawPath(hat)
                        painter.setBrush(rgba(*st.secondary_rgb, 250))
                        painter.drawRoundedRect(QRectF(hx - r_head * 1.05, y_head - r_head * 0.60, r_head * 2.1, 3.6), 1.8, 1.8)
                        painter.setBrush(rgba(255, 252, 245, 252))
                        painter.drawEllipse(QPointF(hx, y_head - r_head * 1.55), 6.0, 6.0)

                    painter.restore()

                painter.restore()

            def _draw_snowplow(self, painter: QPainter, pl: SnowplowVehicle):
                """Yanıp sönen tepe lambalı, süspansiyon titreşimli ve döner tekerlekli Kar Küreme Aracı."""
                bob = math.sin(pl.bounce_phase) * 0.85 * pl.scale
                painter.save()
                painter.translate(pl.x, pl.y + bob)
                painter.scale(pl.scale * float(pl.dir), pl.scale)

                cone = QPolygonF([QPointF(26.0, -18.0), QPointF(82.0, -32.0), QPointF(82.0, -4.0)])
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(255, 245, 175, 55))
                painter.drawPolygon(cone)

                painter.setPen(QPen(rgba(145, 56, 12, 240), 1.4))
                painter.setBrush(rgba(242, 134, 28, 250))
                painter.drawRoundedRect(QRectF(-34.0, -32.0, 38.0, 20.0), 3.0, 3.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(230, 242, 255, 240))
                painter.drawChord(QRectF(-32.0, -39.0, 34.0, 14.0), 0, 180 * 16)

                painter.setPen(QPen(rgba(145, 56, 12, 240), 1.4))
                painter.setBrush(rgba(252, 162, 36, 252))
                painter.drawRoundedRect(QRectF(4.0, -36.0, 23.0, 24.0), 4.0, 4.0)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(175, 224, 252, 245))
                painter.drawRoundedRect(QRectF(11.0, -33.0, 13.0, 11.0), 2.0, 2.0)

                flash = 0.5 + 0.5 * math.sin(pl.beacon_phase)
                painter.setBrush(rgba(255, 210, 40, 90 + flash * 165))
                painter.drawEllipse(QPointF(14.0, -40.0), 6.5 + flash * 4.5, 6.5 + flash * 4.5)
                painter.setBrush(rgba(255, 180, 20, 255))
                painter.drawRoundedRect(QRectF(11.0, -41.0, 6.0, 5.0), 1.5, 1.5)

                painter.setPen(QPen(rgba(60, 72, 86, 250), 2.5))
                painter.drawLine(QPointF(26.0, -14.0), QPointF(36.0, -12.0))
                blade = QPainterPath()
                blade.moveTo(35.0, -28.0)
                blade.quadTo(44.0, -14.0, 39.0, -1.0)
                blade.lineTo(34.0, -1.0)
                blade.quadTo(38.0, -14.0, 30.0, -26.0)
                blade.closeSubpath()
                painter.setPen(QPen(rgba(58, 68, 80, 250), 1.4))
                painter.setBrush(rgba(218, 226, 236, 252))
                painter.drawPath(blade)

                for wx in (-22.0, 14.0):
                    painter.setPen(QPen(rgba(20, 24, 30, 255), 2.0))
                    painter.setBrush(rgba(42, 48, 56, 255))
                    painter.drawEllipse(QPointF(wx, -9.0), 9.0, 9.0)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(rgba(195, 208, 222, 250))
                    painter.drawEllipse(QPointF(wx, -9.0), 4.2, 4.2)
                    painter.setPen(QPen(rgba(70, 82, 96, 230), 1.3))
                    rad_a = math.radians(pl.wheel_angle)
                    painter.drawLine(
                        QPointF(wx - math.cos(rad_a) * 3.8, -9.0 - math.sin(rad_a) * 3.8),
                        QPointF(wx + math.cos(rad_a) * 3.8, -9.0 + math.sin(rad_a) * 3.8),
                    )

                painter.restore()

            def _draw_sowing_farmer(self, painter: QPainter, fm: SowingFarmer, ground_y: float):
                painter.save()
                painter.translate(fm.x, ground_y)
                painter.scale(float(fm.dir), 1.0)
                leg_sw = math.sin(fm.walk_phase) * 9.0
                bob = abs(math.cos(fm.walk_phase)) * 2.2

                leg_pen = QPen(rgba(54, 62, 78, 242), 3.4)
                leg_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(leg_pen)
                painter.drawLine(QPointF(0.0, -16.0 - bob), QPointF(leg_sw, -1.0))
                painter.drawLine(QPointF(0.0, -16.0 - bob), QPointF(-leg_sw, -1.0))

                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(*fm.shirt_rgb, 245))
                painter.drawRoundedRect(QRectF(-6.0, -34.0 - bob, 12.0, 19.0), 4.0, 4.0)
                painter.setBrush(rgba(162, 122, 72, 240))
                painter.drawEllipse(QPointF(4.5, -20.0 - bob), 4.5, 3.8)
                painter.setBrush(rgba(244, 206, 174, 250))
                painter.drawEllipse(QPointF(0.0, -40.0 - bob), 5.6, 5.6)
                painter.setBrush(rgba(*fm.hat_rgb, 250))
                painter.drawEllipse(QPointF(0.0, -44.2 - bob), 10.5, 2.8)
                painter.drawChord(QRectF(-5.5, -50.5 - bob, 11.0, 11.0), 0, 180 * 16)

                arm_pen = QPen(rgba(232, 192, 160, 248), 3.0)
                arm_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                painter.setPen(arm_pen)
                swing_ang = lerp(0.55, -2.15, fm.throw_anim) if fm.throw_anim > 0.0 else (0.65 + math.sin(fm.walk_phase + math.pi) * 0.45)
                sh_y = -31.0 - bob
                painter.drawLine(QPointF(2.0, sh_y), QPointF(math.cos(swing_ang) * 14.0, sh_y + math.sin(swing_ang) * 14.0))
                painter.restore()

            def _draw_seed_arc(self, painter: QPainter, arc: ThrownSeedArc):
                if len(arc.trail) >= 2:
                    path = QPainterPath()
                    path.moveTo(arc.trail[0][0], arc.trail[0][1])
                    for tx, ty in arc.trail[1:]:
                        path.lineTo(tx, ty)
                    col = (242, 224, 132, 195) if arc.viable else (210, 175, 145, 165)
                    painter.setPen(QPen(rgba(*col), 1.8, Qt.PenStyle.DashLine))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawPath(path)
                lx, ly = arc.trail[-1]
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(rgba(138, 92, 46, 250))
                painter.drawEllipse(QPointF(lx, ly), 3.2, 2.3)

            def _draw_lifecycle_plant(self, painter: QPainter, sim: SeasonSimulation, pl: LifecyclePlant):
                st = pl.stage
                if st == 0:
                    al = pl.alpha * 245.0
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(rgba(126, 84, 44, al))
                    painter.drawEllipse(QPointF(pl.x, pl.ground_y - 2.2), 3.6, 2.5)
                    if not pl.viable:
                        painter.setPen(QPen(rgba(180, 210, 235, al * 0.55), 1.0))
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        painter.drawEllipse(QPointF(pl.x, pl.ground_y - 2.2), 6.2, 3.4)
                    return

                if st == 1:
                    grow_f = smoothstep(0.08, 0.20, pl.progress)
                    w_bend = sim.eff_wind * 0.08
                    pen = QPen(rgba(96, 194, 88, 235), 2.1)
                    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(pen)
                    for off_x, bh, ph in pl.tuft_blades:
                        h_cur = bh * (0.35 + 0.65 * grow_f)
                        sw = w_bend + math.sin(sim.elapsed * 2.5 + ph) * (2.0 + sim.gust_factor * 5.0)
                        painter.drawLine(QPointF(pl.x + off_x * 0.45, pl.ground_y + 1.0), QPointF(pl.x + off_x + sw, pl.ground_y - h_cur))
                    return

                self._draw_tree_11slice(painter, pl.root)

            def _draw_tree_11slice(self, painter: QPainter, root: TreeBranch):
                self._draw_branches_11slice(painter, root)
                self._draw_leaves_11slice_fast(painter, root)

            def _draw_branches_11slice(self, painter: QPainter, br: TreeBranch):
                if br.visible_scale <= 0.01:
                    return
                pts = br.pts
                path = QPainterPath()
                path.moveTo(pts[0][0], pts[0][1])
                for px, py in pts[1:]:
                    path.lineTo(px, py)
                pen = QPen(rgba(74, 54, 44, 245), br.cur_thickness)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPath(path)

                if br.snow_load > 0.04 and br.depth >= 1:
                    off_y = -br.cur_thickness * 0.35
                    sp = QPainterPath()
                    sp.moveTo(pts[0][0], pts[0][1] + off_y)
                    for px, py in pts[1:]:
                        sp.lineTo(px, py + off_y)
                    s_pen = QPen(rgba(246, 252, 255, min(245.0, br.snow_load * 260.0)), max(1.6, br.cur_thickness * 0.72 * br.snow_load))
                    s_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                    painter.setPen(s_pen)
                    painter.drawPath(sp)

                for ch in br.children:
                    self._draw_branches_11slice(painter, ch)

            def _draw_leaves_11slice_fast(self, painter: QPainter, br: TreeBranch):
                """Önbellekli QPixmap sprite kullanarak sıfır kasma ile yaprak/çiçek çizimi."""
                if br.visible_scale <= 0.01:
                    return
                for lf in br.leaves:
                    if not lf.attached or lf.growth <= 0.08:
                        continue
                    if lf.growth < 0.28:
                        pm = self.bud_sprite
                        painter.drawPixmap(QPointF(lf.wx - 7.0, lf.wy - 7.0), pm)
                    elif lf.blossom_mix > 0.45:
                        pm = self.blossom_sprites[lf.blossom_idx]
                        painter.drawPixmap(QPointF(lf.wx - 12.0, lf.wy - 12.0), pm)
                    elif lf.autumn_mix > 0.45:
                        pm = self.autumn_leaf_sprites[lf.autumn_idx]
                        painter.drawPixmap(QPointF(lf.wx - 11.0, lf.wy - 11.0), pm)
                    else:
                        pm = self.green_leaf_sprites[lf.green_idx]
                        painter.drawPixmap(QPointF(lf.wx - 11.0, lf.wy - 11.0), pm)

                for ch in br.children:
                    self._draw_leaves_11slice_fast(painter, ch)

            def _draw_meadow(self, painter: QPainter, sim: SeasonSimulation, w: float, ground_y: float, s: float):
                grow = sim.grass_emergence
                if grow <= 0.03:
                    return
                g_rgb = (102, 198, 96) if s < 2.0 else ((68, 168, 76) if s < 3.0 else mix_rgb((68, 168, 76), (196, 152, 64), smoothstep(3.0, 3.6, s)))
                n_bins = len(sim.snow_bins)
                wind_bend = sim.eff_wind * 0.11
                pen = QPen(rgba(*g_rgb, 218), 1.6)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                for bl in sim.meadow:
                    bx = bl.x_ratio * w
                    b_idx = int((bl.x_ratio * sim.w) / sim.BIN_W)
                    sh = sim.snow_bins[b_idx] if 0 <= b_idx < n_bins else 0.0
                    eff_h = bl.h_max * grow * clamp(1.0 - sh / 9.0, 0.0, 1.0)
                    if eff_h < 2.0:
                        continue
                    sway = wind_bend + math.sin(sim.elapsed * 2.5 + bl.phase) * (2.2 + sim.wind_gust * 0.09)
                    tx, ty = bx + bl.lean * eff_h + sway, ground_y - eff_h
                    painter.setPen(pen)
                    painter.drawLine(QPointF(bx, ground_y + 1.0), QPointF(tx, ty))
                    if bl.has_flower and 1.12 <= s <= 2.92:
                        f_bloom = smoothstep(1.12 + bl.bloom_order * 0.25, 1.32 + bl.bloom_order * 0.25, s)
                        if s > 2.65:
                            f_bloom *= 1.0 - smoothstep(2.65, 2.92, s)
                        if f_bloom > 0.12:
                            fr = 3.2 * f_bloom
                            painter.setPen(Qt.PenStyle.NoPen)
                            painter.setBrush(rgba(*bl.flower_rgb, 235))
                            painter.drawEllipse(QPointF(tx, ty), fr, fr)

        # --------------------------------------------------------------------
        # ŞEFFAF MASAÜSTÜ KATMANI VE GERÇEK HAREKETLİ CANLI KİLİT EKRANI
        # --------------------------------------------------------------------
        class OverlayWindow(QWidget):
            def __init__(self, sim: SeasonSimulation, renderer: SceneRenderer):
                super().__init__()
                self.sim = sim
                self.renderer = renderer
                self.setWindowTitle("Dört Mevsim Canlı Katman")
                flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | Qt.WindowType.Tool
                if hasattr(Qt.WindowType, "WindowTransparentForInput"):
                    flags |= Qt.WindowType.WindowTransparentForInput
                self.setWindowFlags(flags)
                self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
                self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
                self.sync_geometry()

            def showEvent(self, event):
                super().showEvent(event)
                try:
                    hwnd = int(self.winId())
                    style = int(_get_win_long(hwnd, -20))
                    _set_win_long(hwnd, -20, style | 0x00080000 | 0x00000020 | 0x00000080 | 0x08000000)
                except Exception:
                    pass

            def sync_geometry(self):
                screen = QApplication.primaryScreen()
                if screen is None:
                    return
                fg = screen.geometry()
                ag = screen.availableGeometry()
                w, h = fg.width(), max(240, fg.height() - 1)
                self.setGeometry(fg.left(), fg.top(), w, h)
                gy = float(max(120, (ag.bottom() - fg.top()) - 56)) if ag.bottom() < fg.bottom() else float(h - 58)
                self.sim.resize(float(w), float(h), gy)

            def paintEvent(self, _event):
                if not self.sim.overlay_visible:
                    return
                painter = QPainter(self)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    painter.fillRect(0, 0, 1, 1, QColor(255, 255, 255, 1))
                    self.renderer.paint_scene(painter, self.sim, self.sim.w, self.sim.h, self.sim.ground_y, full_backdrop=False)
                except Exception:
                    pass
                finally:
                    painter.end()

        class LiveLockScreenWindow(QWidget):
            """
            Gerçek zamanlı hareketli Canlı Kilit Ekranı:
            Saat, tarih, mevsim, sıcaklık ve tüm canlı doğa animasyonlarını tam ekran kesintisiz çalıştırır.
            """

            def __init__(self, sim: SeasonSimulation, renderer: SceneRenderer):
                super().__init__()
                self.sim = sim
                self.renderer = renderer
                self.setWindowTitle("Dört Mevsim Canlı Kilit Ekranı")
                self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint)
                self.setCursor(Qt.CursorShape.PointingHandCursor)

            def activate_lock(self):
                screen = QApplication.primaryScreen()
                if screen is not None:
                    self.setGeometry(screen.geometry())
                self.showFullScreen()
                self.raise_()
                self.activateWindow()

            def mousePressEvent(self, _event):
                self.hide()

            def keyPressEvent(self, event):
                if event.key() in (Qt.Key.Key_Escape, Qt.Key.Key_Space, Qt.Key.Key_Return):
                    self.hide()

            def paintEvent(self, _event):
                painter = QPainter(self)
                try:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    w, h = float(self.width()), float(self.height())
                    self.renderer.paint_scene(painter, self.sim, w, h, h - 14.0, full_backdrop=True)

                    now = datetime.now().astimezone()
                    time_str = now.strftime("%H:%M")
                    days_tr = ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
                    months_tr = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
                    date_str = f"{now.day} {months_tr[now.month - 1]} {now.year}, {days_tr[now.weekday()]}"
                    s_name = SEASON_NAMES[int(self.sim.season_pos) % 4]

                    painter.setPen(rgba(255, 255, 255, 245))
                    painter.setFont(QFont("Segoe UI Light", 74, QFont.Weight.Light))
                    painter.drawText(QRectF(0.0, h * 0.14, w, 120.0), Qt.AlignmentFlag.AlignCenter, time_str)

                    painter.setFont(QFont("Segoe UI", 20, QFont.Weight.Normal))
                    painter.drawText(QRectF(0.0, h * 0.14 + 108.0, w, 44.0), Qt.AlignmentFlag.AlignCenter, date_str)

                    painter.setPen(rgba(220, 238, 255, 220))
                    painter.setFont(QFont("Segoe UI", 13))
                    painter.drawText(
                        QRectF(0.0, h * 0.14 + 150.0, w, 34.0),
                        Qt.AlignmentFlag.AlignCenter,
                        f"{s_name} · {self.sim.temperature:+.1f} °C  |  Kilidi açmak için tıklayın veya ESC'ye basın",
                    )
                except Exception:
                    pass
                finally:
                    painter.end()

        # --------------------------------------------------------------------
        # KONTROL MERKEZİ PENCERESİ
        # --------------------------------------------------------------------
        class ControlCenterWindow(QWidget):
            def __init__(self, controller):
                super().__init__()
                self.ctrl = controller
                self.sim = controller.sim
                self._updating_ui = False

                self.setWindowTitle("Dört Mevsim Canlı Doğa - Kontrol Merkezi")
                self.setMinimumWidth(590)
                self.setStyleSheet(
                    """
                    QWidget { background-color: #0F172A; color: #F1F5F9; font-family: 'Segoe UI'; font-size: 12px; }
                    QGroupBox { border: 1px solid #334155; border-radius: 8px; margin-top: 9px; padding-top: 9px; font-weight: bold; color: #93C5FD; }
                    QGroupBox::title { subcontrol-origin: margin; left: 10px; padding: 0 5px; }
                    QPushButton { background-color: #1E293B; border: 1px solid #475569; border-radius: 6px; padding: 6px 10px; font-weight: 600; }
                    QPushButton:hover { background-color: #334155; border-color: #60A5FA; }
                    QPushButton:checked { background-color: #14532D; border-color: #4ADE80; color: #DCFCE7; }
                    QComboBox { background-color: #1E293B; border: 1px solid #475569; border-radius: 5px; padding: 4px 8px; }
                    QSlider::groove:horizontal { height: 6px; background: #334155; border-radius: 3px; }
                    QSlider::handle:horizontal { background: #38BDF8; width: 14px; margin: -4px 0; border-radius: 7px; }
                    """
                )

                root = QVBoxLayout(self)
                root.setSpacing(7)

                self.status_banner = QLabel()
                self.status_banner.setFont(QFont("Segoe UI", 10, QFont.Weight.Bold))
                self.status_banner.setStyleSheet("background-color: #1E293B; border-radius: 6px; padding: 8px; color: #E0F2FE;")
                root.addWidget(self.status_banner)

                # Üst Butonlar
                top_row = QHBoxLayout()
                self.btn_pause = QPushButton("Efekti Duraklat")
                self.btn_pause.clicked.connect(self.ctrl.toggle_pause)
                top_row.addWidget(self.btn_pause)

                btn_hide = QPushButton("Paneli Gizle (Arka Planda Çalışsın)")
                btn_hide.clicked.connect(self.hide)
                top_row.addWidget(btn_hide)

                btn_quit = QPushButton("Uygulamayı Kapat")
                btn_quit.setStyleSheet("background-color: #7F1D1D; border-color: #EF4444; color: #FFFFFF;")
                btn_quit.clicked.connect(self.ctrl.quit_app)
                top_row.addWidget(btn_quit)
                root.addLayout(top_row)

                # Hızlı Etkileşim Butonları
                chip_row = QHBoxLayout()
                self.btn_sow = QPushButton("🌱 Tohum Ek")
                self.btn_sow.clicked.connect(self._on_sow_clicked)
                chip_row.addWidget(self.btn_sow)

                btn_plow = QPushButton("🚜 Kar Küreme Çağır")
                btn_plow.clicked.connect(lambda: self.sim.summon_snowplows("manual"))
                chip_row.addWidget(btn_plow)

                btn_snow_char = QPushButton("⛄ Kardan Figür Ekle")
                btn_snow_char.clicked.connect(self._on_spawn_snow_char)
                chip_row.addWidget(btn_snow_char)
                root.addLayout(chip_row)

                # Grup 1: Mevsim ve Doğa Döngüsü
                grp_season = QGroupBox("Mevsim Kontrolü ve 6 Evreli Doğa Döngüsü")
                lay_s = QVBoxLayout(grp_season)
                row_mode = QHBoxLayout()
                row_mode.addWidget(QLabel("Zaman Modu:"))
                self.cmb_mode = QComboBox()
                self.mode_keys = ["real_time", "cycle_normal", "cycle_fast", "cycle_ultra", "manual"]
                self.cmb_mode.addItems(
                    [
                        "Otomatik (Gerçek Tarih ve Saat)",
                        "Otomatik Döngü - Normal (1 Mevsim = 90 sn)",
                        "Hızlandırma Modu - Hızlı (1 Mevsim = 25 sn)",
                        "Hızlandırma Modu - Time-Lapse (1 Mevsim = 10 sn)",
                        "Manuel Mevsim Kontrolü",
                    ]
                )
                self.cmb_mode.currentIndexChanged.connect(self._on_mode_changed)
                row_mode.addWidget(self.cmb_mode, 1)
                lay_s.addLayout(row_mode)

                row_sbtns = QHBoxLayout()
                for s_title, s_val in [("İlkbahar", 1.35), ("Yaz", 2.45), ("Sonbahar", 3.45), ("Kış", 0.35)]:
                    b = QPushButton(s_title)
                    b.clicked.connect(lambda _c=False, val=s_val: self.ctrl.select_manual_season(val))
                    row_sbtns.addWidget(b)
                lay_s.addLayout(row_sbtns)

                row_scrub = QHBoxLayout()
                row_scrub.addWidget(QLabel("Mevsim Çizgisi:"))
                self.sld_season = QSlider(Qt.Orientation.Horizontal)
                self.sld_season.setRange(0, 399)
                self.sld_season.valueChanged.connect(self._on_season_scrub)
                row_scrub.addWidget(self.sld_season, 1)
                lay_s.addLayout(row_scrub)

                self.lbl_lifecycle = QLabel("Doğa: Tohum → Çim → Fidan → Genç ağaç → Ağaç → Yaşlı ağaç")
                self.lbl_lifecycle.setStyleSheet("color: #86EFAC; font-size: 11px;")
                lay_s.addWidget(self.lbl_lifecycle)
                root.addWidget(grp_season)

                # Grup 2: Kar, Rüzgar ve Otomatik Kar Küreme
                grp_weather = QGroupBox("Kar Yoğunluğu, 11-Dilimli Rüzgar ve Otomatik Kar Küreme")
                grid_w = QGridLayout(grp_weather)
                grid_w.addWidget(QLabel("Hava Durumu:"), 0, 0)
                self.cmb_weather = QComboBox()
                self.weather_keys = ["auto", "sunny", "stormy", "night"]
                self.cmb_weather.addItems(["Mevsime Göre Doğal Hava", "Güneş Açsın (Karları Eritsin)", "Yoğun Yağış / Tipi", "Açık Gece / Ay Işığı"])
                self.cmb_weather.currentIndexChanged.connect(self._on_weather_changed)
                grid_w.addWidget(self.cmb_weather, 0, 1, 1, 2)

                grid_w.addWidget(QLabel("Kar / Yağış Yoğunluğu:"), 1, 0)
                self.sld_density = QSlider(Qt.Orientation.Horizontal)
                self.sld_density.setRange(0, 440)
                self.sld_density.valueChanged.connect(self._on_sliders_changed)
                grid_w.addWidget(self.sld_density, 1, 1)
                self.lbl_density = QLabel("Orta (220)")
                self.lbl_density.setMinimumWidth(105)
                grid_w.addWidget(self.lbl_density, 1, 2)

                grid_w.addWidget(QLabel("Rüzgar Hızı ve Yönü:"), 2, 0)
                self.sld_wind = QSlider(Qt.Orientation.Horizontal)
                self.sld_wind.setRange(-180, 180)
                self.sld_wind.valueChanged.connect(self._on_sliders_changed)
                grid_w.addWidget(self.sld_wind, 2, 1)
                self.lbl_wind = QLabel("Hafif (+28)")
                grid_w.addWidget(self.lbl_wind, 2, 2)

                grid_w.addWidget(QLabel("Rüzgar Şiddeti:"), 3, 0)
                self.sld_gust = QSlider(Qt.Orientation.Horizontal)
                self.sld_gust.setRange(0, 100)
                self.sld_gust.valueChanged.connect(self._on_sliders_changed)
                grid_w.addWidget(self.sld_gust, 3, 1)
                self.lbl_gust = QLabel("Hafif (%36)")
                grid_w.addWidget(self.lbl_gust, 3, 2)

                chk_row = QHBoxLayout()
                self.chk_scenery = QCheckBox("Doğa Sahnesi")
                self.chk_scenery.toggled.connect(self._on_checks_changed)
                chk_row.addWidget(self.chk_scenery)
                self.chk_mouse = QCheckBox("Fare Rüzgarı")
                self.chk_mouse.toggled.connect(self._on_checks_changed)
                chk_row.addWidget(self.chk_mouse)
                self.chk_auto_plow = QCheckBox("Otomatik Kar Küreme (1/8 Seviye)")
                self.chk_auto_plow.toggled.connect(self._on_checks_changed)
                chk_row.addWidget(self.chk_auto_plow)
                grid_w.addLayout(chk_row, 4, 0, 1, 3)
                root.addWidget(grp_weather)

                # Grup 3: Mevcut Arka Planı Koru & Hareketli Canlı Kilit Ekranı
                grp_bg = QGroupBox("Masaüstü Arka Planı ve Hareketli Kilit Ekranı (Yalnızca Masaüstünde Aktif)")
                lay_bg = QVBoxLayout(grp_bg)

                self.chk_keep_wp = QCheckBox("Mevcut Arka Planı Koru (Doğa Olaylarını Kendi Masaüstü Resmimde Çalıştır)")
                self.chk_keep_wp.setStyleSheet("color: #86EFAC; font-weight: bold;")
                self.chk_keep_wp.toggled.connect(self._on_checks_changed)
                lay_bg.addWidget(self.chk_keep_wp)

                self.chk_overlay = QCheckBox("Masaüstü Canlı Katmanı Açık (Başka Uygulamaya Geçince Otomatik Gizlenir)")
                self.chk_overlay.toggled.connect(self._on_checks_changed)
                lay_bg.addWidget(self.chk_overlay)

                bg_btns = QHBoxLayout()
                btn_live_ls = QPushButton("🔒 Canlı Kilit Ekranını Başlat (Gerçek Hareketli)")
                btn_live_ls.setStyleSheet("background-color: #1D4ED8; border-color: #60A5FA; color: #FFFFFF;")
                btn_live_ls.clicked.connect(self.ctrl.start_live_lockscreen)
                bg_btns.addWidget(btn_live_ls)

                self.btn_wp = QPushButton("Masaüstü Resmi Yap")
                self.btn_wp.clicked.connect(self.ctrl.apply_embedded_desktop_backdrop)
                bg_btns.addWidget(self.btn_wp)

                btn_win_ls = QPushButton("Windows Kilit Görseli Yap")
                btn_win_ls.clicked.connect(lambda: self.ctrl.trigger_backdrop(False, True, False))
                bg_btns.addWidget(btn_win_ls)
                lay_bg.addLayout(bg_btns)
                root.addWidget(grp_bg)

                self.lbl_tips = QLabel(
                    "Kontroller: Sağ Tık = Minik kartopu oluştur | İmleçle tıklamadan sağdan/soldan it = Yuvarlayıp büyüt | Sol Tık = Tut & üst üste koy (3 top = Kardan Figür!) | Orta Tuş = Kar Küreme!"
                )
                self.lbl_tips.setWordWrap(True)
                self.lbl_tips.setStyleSheet("color: #7DD3FC; font-size: 11px;")
                root.addWidget(self.lbl_tips)

                self.lbl_footer = QLabel("Hazır. Masaüstünde sıfır dosya oluşturulur; düşük CPU modunda çalışıyor.")
                self.lbl_footer.setStyleSheet("color: #94A3B8; font-size: 11px;")
                root.addWidget(self.lbl_footer)

                self.sync_from_sim()
                self.update_live_telemetry()

            def sync_from_sim(self):
                self._updating_ui = True
                if self.sim.season_mode in self.mode_keys:
                    self.cmb_mode.setCurrentIndex(self.mode_keys.index(self.sim.season_mode))
                if self.sim.weather_mode in self.weather_keys:
                    self.cmb_weather.setCurrentIndex(self.weather_keys.index(self.sim.weather_mode))
                self.sld_density.setValue(int(self.sim.snow_density))
                self.sld_wind.setValue(int(self.sim.wind_speed))
                self.sld_gust.setValue(int(self.sim.wind_gust))
                self.chk_scenery.setChecked(self.sim.show_scenery)
                self.chk_mouse.setChecked(self.sim.mouse_wind)
                self.chk_auto_plow.setChecked(self.sim.auto_plow_enabled)
                self.chk_keep_wp.setChecked(self.sim.keep_user_wallpaper)
                self.chk_overlay.setChecked(self.sim.overlay_visible)
                self.btn_wp.setEnabled(True)
                self.btn_pause.setText("Efekti Başlat" if self.sim.paused else "Efekti Duraklat")
                self._update_value_labels()
                self._updating_ui = False

            def _update_value_labels(self):
                self.lbl_density.setText(f"{snow_density_tier_label(int(self.sim.snow_density))} ({int(self.sim.snow_density)})")
                self.lbl_wind.setText(f"{wind_speed_tier_label(self.sim.wind_speed)} ({int(self.sim.wind_speed):+d})")
                self.lbl_gust.setText(f"{wind_gust_tier_label(self.sim.wind_gust)} (%{int(self.sim.wind_gust)})")

            def update_live_telemetry(self):
                s = self.sim.season_pos % 4.0
                s_name = SEASON_NAMES[int(s) % 4]
                pct = int((s - int(s)) * 100)
                max_s = max(self.sim.snow_bins) if self.sim.snow_bins else 0.0
                plow_pct = int(clamp((max_s / max(1.0, self.sim.auto_plow_threshold_px)) * 100.0, 0, 100))
                self.status_banner.setText(
                    f"Mevsim: {s_name} (%{pct}) | {self.sim.temperature:+.1f} °C | Kar Seviyesi: %{plow_pct} | {wind_speed_tier_label(self.sim.wind_speed)}"
                )

                counts = [0] * 6
                for pl in self.sim.plants:
                    counts[pl.stage] += 1
                self.lbl_lifecycle.setText(
                    f"Doğa ({len(self.sim.plants)} bitki, {len(self.sim.farmers)} eken) — "
                    + " · ".join(f"{STAGE_NAMES[i]}:{counts[i]}" for i in range(6))
                )

                if self.sim.last_feedback:
                    self.lbl_footer.setText(self.sim.last_feedback)
                    self.sim.last_feedback = ""

                if not self.sld_season.isSliderDown():
                    self._updating_ui = True
                    self.sld_season.setValue(int(s * 100) % 400)
                    self._updating_ui = False

            def _on_sow_clicked(self):
                self.sim.trigger_sowing_action()
                self.update_live_telemetry()

            def _on_spawn_snow_char(self):
                st = self.sim.spawn_random_snow_character()
                names = {"snowman": "⛄ Kardan adam", "snowwoman": "👩 Kar kadın", "snowchild": "🧒 Kardan çocuk"}
                self.lbl_footer.setText(f"Sahneye eklendi: {names.get(st.scenario, 'Kardan figür')}!")

            def _on_mode_changed(self, idx: int):
                if self._updating_ui:
                    return
                self.sim.season_mode = self.mode_keys[idx]
                if self.sim.season_mode == "manual":
                    self.sim.manual_target = self.sim.season_pos
                self.ctrl.save_settings()
                self.ctrl.sync_menus()

            def _on_season_scrub(self, val: int):
                if self._updating_ui:
                    return
                self.sim.season_mode = "manual"
                self.sim.season_pos = val / 100.0
                self.sim.manual_target = self.sim.season_pos
                self.sync_from_sim()
                self.update_live_telemetry()

            def _on_weather_changed(self, idx: int):
                if self._updating_ui:
                    return
                self.sim.weather_mode = self.weather_keys[idx]
                self.ctrl.save_settings()
                self.ctrl.sync_menus()

            def _on_sliders_changed(self):
                if self._updating_ui:
                    return
                self.sim.snow_density = self.sld_density.value()
                self.sim.wind_speed = float(self.sld_wind.value())
                self.sim.wind_gust = float(self.sld_gust.value())
                self._update_value_labels()
                self.ctrl.save_settings()

            def _on_checks_changed(self):
                if self._updating_ui:
                    return
                self.sim.show_scenery = self.chk_scenery.isChecked()
                self.sim.mouse_wind = self.chk_mouse.isChecked()
                self.sim.auto_plow_enabled = self.chk_auto_plow.isChecked()
                self.sim.keep_user_wallpaper = self.chk_keep_wp.isChecked()
                self.sim.overlay_visible = self.chk_overlay.isChecked()
                self.ctrl.overlay.update()
                self.ctrl.save_settings()

            def closeEvent(self, event):
                event.ignore()
                self.hide()

        # --------------------------------------------------------------------
        # ANA UYGULAMA DENETLEYİCİSİ (30 FPS OPTİMİZE + MASAÜSTÜ FİLTRESİ)
        # --------------------------------------------------------------------
        class AppController:
            VK_LBUTTON = 0x01
            VK_RBUTTON = 0x02
            VK_MBUTTON = 0x04

            def __init__(self, app: QApplication):
                self.app = app
                screen = app.primaryScreen()
                fg = screen.geometry()
                ag = screen.availableGeometry()
                w, h = float(fg.width()), float(max(240, fg.height() - 1))
                gy = float(ag.bottom() - fg.top()) if ag.bottom() < fg.bottom() else float(h - 2)

                self.sim = SeasonSimulation(w, h, gy)
                self.load_settings()

                self.renderer = SceneRenderer()
                self.desktop_tracker = Win32DesktopTracker()
                self.bridge = StatusBridge()
                self.bridge.message_ready.connect(self._on_status_message)
                self.backdrop_worker = BackdropWorker(self.bridge)

                self.overlay = OverlayWindow(self.sim, self.renderer)
                self.live_lock = LiveLockScreenWindow(self.sim, self.renderer)
                self.panel = ControlCenterWindow(self)
                self._setup_tray()
                self._setup_ipc_socket()

                if screen is not None:
                    screen.geometryChanged.connect(lambda _: self.overlay.sync_geometry())
                    screen.availableGeometryChanged.connect(lambda _: self.overlay.sync_geometry())

                pos = self.overlay.mapFromGlobal(QCursor.pos())
                self.prev_mx, self.prev_my = float(pos.x()), float(pos.y())
                self.prev_lmb = False
                self.prev_rmb = False
                self.prev_mmb = False
                self.last_t = time.perf_counter()
                self.ui_acc = 0.0
                self._desktop_active = True

                # 33 ms (~30 FPS): akıcı animasyon + düşük CPU kullanımı
                self.timer = QTimer()
                self.timer.timeout.connect(self._tick)
                self.timer.start(33)

                self.overlay.show()
                self.panel.show()

            def _setup_ipc_socket(self):
                self.ipc_sock = None
                try:
                    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sock.bind((IPC_HOST, IPC_PORT))
                    sock.setblocking(False)
                    self.ipc_sock = sock
                except OSError:
                    self.ipc_sock = None

            def _poll_ipc_socket(self):
                if self.ipc_sock is None:
                    return
                try:
                    data, _ = self.ipc_sock.recvfrom(256)
                except OSError:
                    return
                cmd = data.decode("utf-8", errors="ignore").strip()
                if cmd == "QUIT":
                    self.quit_app()
                elif cmd == "SHOW_PANEL":
                    self.show_panel()
                elif cmd == "LIVE_LOCKSCREEN":
                    self.start_live_lockscreen()
                elif cmd == "SUMMON_PLOWS":
                    self.sim.summon_snowplows("manual")

            def _build_icon(self) -> QIcon:
                pm = QPixmap(64, 64)
                pm.fill(Qt.GlobalColor.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(Qt.PenStyle.NoPen)
                g = QLinearGradient(0, 0, 64, 64)
                g.setColorAt(0.0, rgba(30, 108, 198))
                g.setColorAt(1.0, rgba(42, 168, 122))
                p.setBrush(QBrush(g))
                p.drawRoundedRect(QRectF(4, 4, 56, 56), 14, 14)
                p.setBrush(rgba(255, 214, 74))
                p.drawEllipse(QPointF(44, 20), 9, 9)
                pen = QPen(rgba(255, 255, 255), 3.2)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                for i in range(6):
                    a = i * (math.pi / 3.0)
                    p.drawLine(QPointF(26, 36), QPointF(26 + math.cos(a) * 14, 36 + math.sin(a) * 14))
                p.end()
                return QIcon(pm)

            def _setup_tray(self):
                icon = self._build_icon()
                self.panel.setWindowIcon(icon)
                self.tray = QSystemTrayIcon(icon, self.overlay)
                self.tray.setToolTip("Dört Mevsim Canlı Doğa")
                self.menu = QMenu()

                act_open = QAction("Kontrol Merkezini Aç", self.menu)
                act_open.triggered.connect(self.show_panel)
                self.menu.addAction(act_open)

                self.act_pause = QAction("Efekti Duraklat", self.menu)
                self.act_pause.triggered.connect(self.toggle_pause)
                self.menu.addAction(self.act_pause)
                self.menu.addSeparator()

                act_ls = QAction("🔒 Canlı Kilit Ekranını Başlat (Hareketli)", self.menu)
                act_ls.triggered.connect(self.start_live_lockscreen)
                self.menu.addAction(act_ls)

                act_plow = QAction("🚜 Kar Küreme Araçlarını Çağır", self.menu)
                act_plow.triggered.connect(lambda: self.sim.summon_snowplows("manual"))
                self.menu.addAction(act_plow)

                act_snow = QAction("⛄ Rastgele Kardan Figür Ekle", self.menu)
                act_snow.triggered.connect(lambda: self.sim.spawn_random_snow_character())
                self.menu.addAction(act_snow)
                self.menu.addSeparator()

                act_quit = QAction("Uygulamayı Kapat", self.menu)
                act_quit.triggered.connect(self.quit_app)
                self.menu.addAction(act_quit)

                self.tray.setContextMenu(self.menu)
                self.tray.activated.connect(self._on_tray_clicked)
                self.tray.show()

            def _on_tray_clicked(self, reason: QSystemTrayIcon.ActivationReason):
                if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
                    self.show_panel()

            def show_panel(self):
                self.panel.show()
                self.panel.raise_()
                self.panel.activateWindow()

            def start_live_lockscreen(self):
                self.live_lock.activate_lock()

            def toggle_pause(self):
                self.sim.paused = not self.sim.paused
                self.sync_menus()

            def select_manual_season(self, target_val: float):
                self.sim.season_mode = "manual"
                self.sim.manual_target = target_val
                self.save_settings()
                self.sync_menus()
                self.panel.update_live_telemetry()

            def sync_menus(self):
                self.act_pause.setText("Efekti Başlat" if self.sim.paused else "Efekti Duraklat")
                self.panel.sync_from_sim()

            def _on_status_message(self, msg: str):
                self.panel.lbl_footer.setText(msg)

            def apply_embedded_desktop_backdrop(self):
                """Uygulamadaki gömülü doğa sahnesini temel arka plan ve Windows masaüstü resmi yapar."""
                if self.backdrop_worker.is_busy():
                    return
                self.sim.use_embedded_backdrop = True
                self.sim.keep_user_wallpaper = False
                self.sim.custom_wallpaper_path = ""
                self.panel.sync_from_sim()
                self.save_settings()
                self.overlay.update()
                self.live_lock.update()
                self.trigger_backdrop(do_wp=True, do_ls=False, silent=False)

            def trigger_backdrop(self, do_wp: bool, do_ls: bool, silent: bool = False):
                if self.backdrop_worker.is_busy():
                    return
                if not do_wp and not do_ls:
                    return
                screen = self.app.primaryScreen()
                if screen is None:
                    return
                fg = screen.geometry()
                dpr = screen.devicePixelRatio()
                rw = max(1280, int(fg.width() * dpr))
                rh = max(720, int(fg.height() * dpr))
                if not silent:
                    self.panel.lbl_footer.setText(
                        "Sahne bellek içinde işleniyor (animasyon arka planda kesintisiz devam ediyor)..."
                    )
                img = self.renderer.render_wallpaper_image(self.sim, rw, rh)
                self.backdrop_worker.apply_async(img, do_wp, do_ls, silent=silent)

            def _tick(self):
                try:
                    now = time.perf_counter()
                    dt = clamp(now - self.last_t, 0.005, 0.06)
                    self.last_t = now

                    self._poll_ipc_socket()

                    screen = self.app.primaryScreen()
                    dpr = screen.devicePixelRatio() if screen is not None else 1.0
                    fg = screen.geometry() if screen is not None else QRect(0, 0, int(self.sim.w), int(self.sim.h))
                    phys_w = max(320, int(fg.width() * dpr))
                    phys_h = max(240, int(fg.height() * dpr))

                    ov_hwnd = int(self.overlay.winId())
                    own_hwnds = {
                        ov_hwnd,
                        int(self.panel.winId()),
                        int(self.live_lock.winId()),
                    }

                    lock_visible = self.live_lock.isVisible()
                    fg_raw = int(user32.GetForegroundWindow()) if user32.GetForegroundWindow() else 0
                    fg_cls = self.desktop_tracker.get_class_name(fg_raw)
                    fg_pid = wt.DWORD(0)
                    if fg_raw:
                        user32.GetWindowThreadProcessId(fg_raw, ctypes.byref(fg_pid))
                    on_file_explorer = (fg_pid.value != os.getpid()) and (
                        fg_cls in self.desktop_tracker.FILE_WINDOW_CLASSES
                    )

                    desktop_ok = lock_visible or self.desktop_tracker.is_desktop_active(own_hwnds, phys_w, phys_h)
                    self._desktop_active = desktop_ok

                    want_overlay = self.sim.overlay_visible and desktop_ok and not lock_visible
                    if want_overlay and not self.overlay.isVisible():
                        self.overlay.show()
                    elif not want_overlay and self.overlay.isVisible():
                        self.overlay.hide()

                    self.ui_acc += dt
                    if self.ui_acc >= 0.25:
                        self.ui_acc = 0.0
                        if self.panel.isVisible():
                            self.panel.update_live_telemetry()

                    if (not desktop_ok and not lock_visible) or self.sim.paused:
                        self.prev_lmb = False
                        self.prev_rmb = False
                        self.prev_mmb = False
                        return

                    gpos = QCursor.pos()
                    mpos = self.overlay.mapFromGlobal(gpos)
                    mx, my = float(mpos.x()), float(mpos.y())
                    mvx = clamp((mx - self.prev_mx) / dt, -2200.0, 2200.0)
                    mvy = clamp((my - self.prev_my) / dt, -2200.0, 2200.0)
                    self.prev_mx, self.prev_my = mx, my

                    cursor_on_panel = False
                    if self.panel.isVisible():
                        pg = self.panel.frameGeometry()
                        ov_tl = self.overlay.geometry().topLeft()
                        self.sim.panel_rect = (
                            float(pg.left() - ov_tl.x()),
                            float(pg.top() - ov_tl.y()),
                            float(pg.width()),
                            float(pg.height()),
                        )
                        cursor_on_panel = pg.contains(gpos)
                    else:
                        self.sim.panel_rect = None

                    if cursor_on_panel or lock_visible or on_file_explorer:
                        lmb_down = False
                        rmb_down = False
                        mmb_down = False
                    else:
                        lmb_down = (user32.GetAsyncKeyState(self.VK_LBUTTON) & 0x8000) != 0
                        rmb_down = (user32.GetAsyncKeyState(self.VK_RBUTTON) & 0x8000) != 0
                        mmb_down = (user32.GetAsyncKeyState(self.VK_MBUTTON) & 0x8000) != 0

                    lmb_pressed = lmb_down and not self.prev_lmb
                    lmb_released = (not lmb_down) and self.prev_lmb
                    rmb_pressed = rmb_down and not self.prev_rmb
                    mmb_pressed = mmb_down and not self.prev_mmb
                    self.prev_lmb = lmb_down
                    self.prev_rmb = rmb_down
                    self.prev_mmb = mmb_down

                    if mmb_pressed:
                        self.sim.summon_snowplows("wheel")

                    win_list = (
                        []
                        if lock_visible
                        else self.desktop_tracker.scan_file_windows(now, ov_hwnd, dpr, phys_w, phys_h, own_hwnds)
                    )

                    if self.sim.seed_mode and lmb_pressed:
                        in_file_win = any(
                            w["x"] <= mx <= w["right"] and w["y"] <= my <= w["bottom"] for w in win_list
                        )
                        if not in_file_win:
                            self.sim.plant_manual_seed(mx, my)

                    self.sim.step(
                        dt,
                        mx,
                        my,
                        mvx,
                        mvy,
                        lmb_down,
                        lmb_pressed,
                        lmb_released,
                        rmb_down,
                        rmb_pressed,
                        win_list,
                    )

                    if lock_visible:
                        self.live_lock.update()
                    elif self.overlay.isVisible():
                        self.overlay.update()
                except Exception as exc:
                    if self.panel.isVisible():
                        self.panel.lbl_footer.setText(f"Kurtarılan çalışma uyarısı: {exc}")

            def save_settings(self):
                save_registry_config(
                    {
                        "season_mode": self.sim.season_mode,
                        "manual_target": self.sim.manual_target,
                        "weather_mode": self.sim.weather_mode,
                        "snow_density": self.sim.snow_density,
                        "wind_speed": self.sim.wind_speed,
                        "wind_gust": self.sim.wind_gust,
                        "mouse_wind": self.sim.mouse_wind,
                        "show_scenery": self.sim.show_scenery,
                        "overlay_visible": self.sim.overlay_visible,
                        "keep_user_wallpaper": self.sim.keep_user_wallpaper,
                        "custom_wallpaper_path": self.sim.custom_wallpaper_path,
                        "use_embedded_backdrop": self.sim.use_embedded_backdrop,
                        "auto_plow_enabled": self.sim.auto_plow_enabled,
                        "seed_mode": self.sim.seed_mode,
                        "anchor_trees_enabled": self.sim.anchor_trees_enabled,
                    }
                )

            def load_settings(self):
                d = load_registry_config()
                if not d:
                    return
                try:
                    self.sim.season_mode = d.get("season_mode", self.sim.season_mode)
                    self.sim.manual_target = float(d.get("manual_target", self.sim.manual_target))
                    self.sim.weather_mode = d.get("weather_mode", self.sim.weather_mode)
                    self.sim.snow_density = int(d.get("snow_density", self.sim.snow_density))
                    self.sim.wind_speed = float(d.get("wind_speed", self.sim.wind_speed))
                    self.sim.wind_gust = float(d.get("wind_gust", self.sim.wind_gust))
                    self.sim.mouse_wind = bool(d.get("mouse_wind", self.sim.mouse_wind))
                    self.sim.show_scenery = bool(d.get("show_scenery", self.sim.show_scenery))
                    self.sim.overlay_visible = bool(d.get("overlay_visible", self.sim.overlay_visible))
                    self.sim.keep_user_wallpaper = bool(d.get("keep_user_wallpaper", False))
                    self.sim.custom_wallpaper_path = str(d.get("custom_wallpaper_path", ""))
                    self.sim.use_embedded_backdrop = bool(d.get("use_embedded_backdrop", False))
                    self.sim.auto_plow_enabled = bool(d.get("auto_plow_enabled", True))
                    self.sim.seed_mode = bool(d.get("seed_mode", False))
                    self.sim.set_anchor_trees(bool(d.get("anchor_trees_enabled", False)))
                except Exception:
                    pass

            def quit_app(self):
                """Uygulamayı, zamanlayıcıları ve tüm arka plan/pencere nesnelerini sıfırdan tamamen sonlandırır."""
                try:
                    self.save_settings()
                except Exception:
                    pass
                try:
                    if hasattr(self, "timer") and self.timer is not None:
                        self.timer.stop()
                except Exception:
                    pass
                try:
                    if hasattr(self, "tray") and self.tray is not None:
                        self.tray.hide()
                        self.tray.setVisible(False)
                except Exception:
                    pass
                try:
                    for w in (getattr(self, "live_lock", None), getattr(self, "overlay", None), getattr(self, "panel", None)):
                        if w is not None:
                            w.hide()
                            w.close()
                except Exception:
                    pass
                if getattr(self, "ipc_sock", None) is not None:
                    try:
                        self.ipc_sock.close()
                    except OSError:
                        pass
                try:
                    if mutex_handle:
                        _k32.CloseHandle(mutex_handle)
                except Exception:
                    pass
                try:
                    self.app.quit()
                except Exception:
                    pass
                os._exit(0)

        app = QApplication(sys.argv)
        app.setQuitOnLastWindowClosed(False)
        _controller = AppController(app)
        exit_code = app.exec()
        if mutex_handle:
            _k32.CloseHandle(mutex_handle)
        os._exit(exit_code if isinstance(exit_code, int) else 0)

    except Exception:
        err = traceback.format_exc()
        if mutex_handle:
            _k32.CloseHandle(mutex_handle)
        _u32.MessageBoxW(0, err, "Dört Mevsim Canlı Doğa - Hata", 0x10)
        os._exit(1)


if __name__ == "__main__":
    if "--gui" in sys.argv:
        run_gui()
    else:
        run_launcher()