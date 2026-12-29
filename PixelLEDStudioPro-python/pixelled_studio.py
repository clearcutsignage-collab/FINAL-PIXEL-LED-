"""PixelLED Studio Pro: map pixel LEDs onto letters, preview effects live, export."""
import json, os, shutil, struct, subprocess, sys, tempfile, traceback
import cv2, ezdxf, numpy as np
from ezdxf.disassemble import recursive_decompose
from ezdxf.path import make_path
from PIL import Image, features
from PyQt6.QtCore import Qt, QTimer, QPointF, QRectF, QElapsedTimer
from PyQt6.QtGui import QAction, QColor, QImage, QKeySequence, QPainter, QPen, QPolygonF
from PyQt6.QtOpenGLWidgets import QOpenGLWidget
from PyQt6.QtSvg import QSvgRenderer
from PyQt6.QtWidgets import *

CONTROLLERS = {"T-1000S (1 Port, 2048px)": (1, 2048), "T-1000B (1 Port, 2048px)": (1, 2048),
               "T-8000 (8 Ports, 1024px/port)": (8, 1024)}
CHIPS = ["WS2811", "WS2812B", "UCS1903", "TM1809", "TM1829"]
ORDERS = {"RGB": [0, 1, 2], "GRB": [1, 0, 2], "BRG": [2, 0, 1]}
EFFECTS = ["Border Chase", "Color Wipe", "Rainbow Flow", "Breathing", "Twinkle", "Strobe", "Solid Dual-Color", "Media Overlay"]
ZONES = ["Outer Border", "Inner Fill"]


class VectorImporter:
    """Returns closed polygons in mm (Y down)."""
    @staticmethod
    def load(path, width_mm=None):
        ext = os.path.splitext(path)[1].lower()
        if ext == ".dxf":
            doc = ezdxf.readfile(path)
            unit = {1: 25.4, 4: 1, 5: 10, 6: 1000}.get(doc.header.get("$INSUNITS", 4), 1)
            polys = []
            for e in recursive_decompose(doc.modelspace()):
                try:
                    for sub in make_path(e).sub_paths():
                        p = np.array([(v.x * unit, -v.y * unit) for v in sub.flattening(0.5 / unit)])
                        if len(p) > 1:
                            polys.append(p)
                except TypeError:
                    continue  # entity has no outline (point, dimension, etc.)
            # join separate lines and arcs into runs
            out = []
            while polys:
                a, joined = polys.pop(0), True
                while joined:
                    joined = False
                    for i, b in enumerate(polys):
                        for c in (b, b[::-1]):
                            if np.linalg.norm(a[-1] - c[0]) < 0.5:
                                a, joined = np.vstack([a, c[1:]]), True
                                polys.pop(i)
                                break
                        if joined:
                            break
                out.append(a)
            return out
        if ext == ".svg":
            r = QSvgRenderer(path)
            if not r.isValid():
                raise ValueError("Invalid SVG file.")
            s = r.defaultSize()
            img = QImage(2000, max(1, int(2000 * s.height() / max(1, s.width()))), QImage.Format.Format_ARGB32)
            img.fill(0)
            p = QPainter(img)
            r.render(p)
            p.end()
            rgba = np.frombuffer(img.constBits().asstring(img.sizeInBytes()), np.uint8).reshape(img.height(), img.width(), 4)
            mask = (rgba[..., 3] > 127).astype(np.uint8)
        else:
            im = np.array(Image.open(path).convert("RGBA"))
            if im[..., 3].min() < 128:
                mask = (im[..., 3] > 127).astype(np.uint8)
            else:  # opaque image: letters are the colour that differs from the corner
                gray = cv2.cvtColor(im[..., :3], cv2.COLOR_RGB2GRAY)
                mask = (cv2.absdiff(gray, int(gray[0, 0])) > 60).astype(np.uint8)
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        k = width_mm / mask.shape[1]
        return [np.vstack([c[:, 0], c[:1, 0]]) * k for c in contours if cv2.contourArea(c) > 20]


class PixelMapper:
    @staticmethod
    def auto_map(polys, spacing, offset, order):
        """offset in mm: positive moves the border inward. Returns points and zone ids."""
        if not polys:
            raise ValueError("Import a vector or image first.")
        every = np.vstack(polys)
        lo, hi = every.min(0), every.max(0)
        k = min(4.0, 4000 / max(1.0, (hi - lo).max()))  # mask pixels per mm
        pad = int(abs(offset) * k) + 4
        mask = np.zeros((int((hi - lo)[1] * k) + 2 * pad, int((hi - lo)[0] * k) + 2 * pad), np.uint8)
        for p in polys:  # XOR keeps holes (O, A, P) open
            one = np.zeros_like(mask)
            cv2.fillPoly(one, [np.int32((p - lo) * k + pad)], 1)
            mask ^= one

        def shrink(mm):
            r = int(round(abs(mm) * k))
            if not r:
                return mask
            ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
            return (cv2.erode if mm > 0 else cv2.dilate)(mask, ker)

        outer = []
        contours, _ = cv2.findContours(shrink(offset), cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
        for c in sorted(contours, key=lambda c: cv2.boundingRect(c)[0]):
            c = np.vstack([c[:, 0], c[:1, 0]]).astype(float)
            d = np.r_[0, np.cumsum(np.linalg.norm(np.diff(c, axis=0), axis=1))]
            n = int(round(d[-1] / (spacing * k)))
            if n:
                t = np.arange(n) * d[-1] / n
                outer.extend(np.c_[np.interp(t, d, c[:, 0]), np.interp(t, d, c[:, 1])])
        core, inner, step = shrink(offset + spacing * 0.8), [], spacing * k
        for row, y in enumerate(np.arange(pad + step / 2, mask.shape[0], step)):
            shift = step / 2 if order == "Zig-Zag" and row % 2 else 0
            xs = [x for x in np.arange(pad + step / 2 + shift, mask.shape[1], step) if core[int(y), int(x)]]
            reverse = row % 2 and order != "Continuous"
            inner.extend((x, y) for x in (xs[::-1] if reverse else xs))
        if order == "Continuous" and inner:  # nearest-neighbour run
            rest = np.array(inner)
            run, rest = [rest[0]], rest[1:]
            while len(rest):
                i = np.argmin(((rest - run[-1]) ** 2).sum(1))
                run.append(rest[i])
                rest = np.delete(rest, i, 0)
            inner = run
        pts = np.array(outer + list(inner), float).reshape(-1, 2)
        return (pts - pad) / k + lo, np.r_[np.zeros(len(outer), int), np.ones(len(inner), int)]


class EffectsEngine:
    def __init__(self):
        self.media = self.video = None
        self.frame_no = -1

    def load_media(self, path):
        self.video = self.media = None
        img = cv2.imread(path)
        if img is None:
            self.video = cv2.VideoCapture(path)
            ok, img = self.video.read()
            if not ok:
                raise ValueError("Could not read that media file.")
        self.media, self.frame_no = img, 0

    def sample(self, uv, t):
        if self.media is None:
            return np.zeros((len(uv), 3))
        if self.video is not None:
            fps = self.video.get(cv2.CAP_PROP_FPS) or 25
            n = int(t * fps) % max(1, int(self.video.get(cv2.CAP_PROP_FRAME_COUNT)))
            if n != self.frame_no:
                if n != self.frame_no + 1:
                    self.video.set(cv2.CAP_PROP_POS_FRAMES, n)
                ok, img = self.video.read()
                if ok:
                    self.media, self.frame_no = img, n
        h, w = self.media.shape[:2]
        return self.media[(uv[:, 1] * (h - 1)).astype(int), (uv[:, 0] * (w - 1)).astype(int), ::-1].astype(float)

    def render(self, pts, zone, zones, t, brightness):
        out = np.zeros((len(pts), 3))
        if not len(pts):
            return out.astype(np.uint8)
        uv = (pts - pts.min(0)) / np.maximum(np.ptp(pts, axis=0), 1e-6)
        for z, cfg in enumerate(zones):
            ids = np.flatnonzero(zone == z)
            n = len(ids)
            if not n:
                continue
            a, b = (np.array(QColor(cfg[c]).getRgb()[:3], float) for c in ("c1", "c2"))
            s, d, fx = cfg["speed"] / 30, cfg["dir"], cfg["fx"]
            i = np.arange(n)
            if fx == "Border Chase":
                head = (t * s * 30 * d) % n
                lvl = np.clip(1 - ((head - i) * d % n) / cfg["trail"], 0, 1)[:, None]
                c = a * lvl + b * 0.08 * (1 - lvl)
            elif fx == "Color Wipe":
                x = uv[ids, 0] if d > 0 else 1 - uv[ids, 0]
                c = np.where((x <= (t * s * 0.5) % 1)[:, None], a, b)
            elif fx == "Rainbow Flow":
                hsv = np.full((n, 1, 3), 255, np.uint8)
                hsv[:, 0, 0] = ((uv[ids, 0] - d * t * s * 0.4) % 1 * 179).astype(np.uint8)
                c = cv2.cvtColor(hsv, cv2.COLOR_HSV2RGB)[:, 0].astype(float)
            elif fx == "Breathing":
                c = np.tile(a * (0.5 - 0.5 * np.cos(t * s * np.pi)), (n, 1))
            elif fx == "Twinkle":
                r = np.sin(i * 91.7 + int(t * s * 8) * 47.3) * 43758.5
                c = np.where(((r % 1) > 0.85)[:, None], a, b * 0.15)
            elif fx == "Strobe":
                c = np.tile(a if (t * s * 6) % 1 < 0.35 else a * 0, (n, 1))
            elif fx == "Solid Dual-Color":
                c = np.where((i % 2 == 0)[:, None], a, b)
            else:
                c = self.sample(uv[ids], t)
            out[ids] = c
        return np.clip(out * brightness, 0, 255).astype(np.uint8)


class ControllerExporter:
    @staticmethod
    def verify(path):
        if not os.path.isfile(path) or os.path.getsize(path) == 0:
            raise IOError(f"Export produced an empty file: {path}")

    @staticmethod
    def led(path, frames, ports, n_ports, chip, order, fps, count):
        """EXPERIMENTAL layout, not verified on hardware.
        Header: 'PLED', chip, ports, pixels/port, fps, frames. Then per frame, port by port, zero padded."""
        groups = [np.flatnonzero(ports == p) for p in range(n_ports)]
        width = max(len(g) for g in groups)
        with open(path, "wb") as f:
            f.write(struct.pack("<4sBBHBI", b"PLED", CHIPS.index(chip), n_ports, width, fps, count))
            for rgb in frames:
                for g in groups:
                    block = np.zeros((width, 3), np.uint8)
                    block[:len(g)] = rgb[g][:, ORDERS[order]]
                    f.write(block.tobytes())

    @staticmethod
    def video(path, images, fps, codec="mp4v"):
        writer = None
        try:
            for img in images:
                if writer is None:
                    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*codec), fps, (img.shape[1], img.shape[0]))
                    if not writer.isOpened():
                        raise IOError("OpenCV could not open the video encoder.")
                writer.write(img[..., ::-1])
        finally:
            if writer:
                writer.release()

    @staticmethod
    def avif(path, images, fps):
        if not features.check("avif"):
            raise RuntimeError("AVIF support is missing. Run: pip install -U \"pillow>=11.3\"")
        seq = [Image.fromarray(i) for i in images]
        seq[0].save(path, save_all=True, append_images=seq[1:], duration=int(1000 / fps), loop=0, quality=90)

    @classmethod
    def swf(cls, path, images, fps):
        exe = shutil.which("ffmpeg")
        if not exe:
            raise RuntimeError("SWF export needs FFmpeg. Install it and add it to PATH.")
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "in.avi")
            cls.video(src, images, fps, "MJPG")
            run = subprocess.run([exe, "-y", "-i", src, "-c:v", "mjpeg", "-q:v", "2", "-an", path], capture_output=True, text=True)
            if run.returncode:
                raise RuntimeError("FFmpeg failed:\n" + run.stderr[-600:])


class Canvas(QOpenGLWidget):
    def __init__(self, win):
        super().__init__()
        self.win, self.zoom, self.off = win, 1.0, QPointF(40, 40)
        self.drag = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.space = self.panned = False

    def to_mm(self, p):
        return np.array([(p.x() - self.off.x()) / self.zoom, (p.y() - self.off.y()) / self.zoom])

    def fit(self):
        w = self.win
        data = list(w.polys) + ([w.pts] if len(w.pts) else [])
        if not data:
            return
        a = np.vstack(data)
        lo, size = a.min(0), np.maximum(np.ptp(a, axis=0), 1)
        self.zoom = min((self.width() - 80) / size[0], (self.height() - 80) / size[1])
        self.off = QPointF(40 - lo[0] * self.zoom, 40 - lo[1] * self.zoom)

    def hit(self, mm):
        w = self.win
        if not len(w.pts):
            return None
        d = np.linalg.norm(w.pts - mm, axis=1)
        i = int(d.argmin())
        return i if d[i] * self.zoom < 9 and w.editable(w.zone[i]) else None

    def paintGL(self):
        w = self.win
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor("#000000"))
        P = lambda v: QPointF(v[0] * self.zoom + self.off.x(), v[1] * self.zoom + self.off.y())
        if w.guide.isChecked():
            p.setPen(QPen(QColor("#2A2A30"), 1))
            for poly in w.polys:
                p.drawPolyline(QPolygonF([P(v) for v in poly]))
        r = max(2.5, min(10, w.spacing.value() * self.zoom * 0.28))
        counts = {}
        for i, (pt, z, port, col) in enumerate(zip(w.pts, w.zone, w.ports, w.colors)):
            counts[port] = counts.get(port, 0) + 1
            if not w.show[z].isChecked():
                continue
            c, at = QColor(*map(int, col)), P(pt)
            glow = QColor(c)
            glow.setAlpha(55)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(glow)
            p.drawEllipse(at, r * 1.8, r * 1.8)
            p.setBrush(c if col.any() else QColor("#222228"))
            p.setPen(QPen(QColor("#FFFFFF"), 1.5) if i in w.sel else Qt.PenStyle.NoPen)
            p.drawEllipse(at, r, r)
            if w.numbers.isChecked() and (r > 7 or counts[port] == 1):
                p.setPen(QColor("#FFB800"))
                p.drawText(at + QPointF(r, -r), f"P{port + 1}:{counts[port]}")
        if w.wiring.isChecked():
            for port in np.unique(w.ports):
                line = [P(v) for v in w.pts[w.ports == port]]
                p.setPen(QPen(QColor.fromHsv(int(port) * 45 + 190, 200, 255, 130), 1))
                p.drawPolyline(QPolygonF(line))
                for a, b in zip(line[::8], line[1::8]):  # direction arrows
                    v = b - a
                    n = max(1.0, (v.x() ** 2 + v.y() ** 2) ** 0.5)
                    u, m = v / n, (a + b) / 2
                    s = QPointF(-u.y(), u.x())
                    p.drawPolyline(QPolygonF([m - u * 6 + s * 4, m, m - u * 6 - s * 4]))
        p.end()

    def wheelEvent(self, e):
        before = self.to_mm(e.position())
        self.zoom *= 1.15 if e.angleDelta().y() > 0 else 1 / 1.15
        self.off = e.position() - QPointF(*before) * self.zoom

    def mousePressEvent(self, e):
        w, mm = self.win, self.to_mm(e.position())
        if e.button() == Qt.MouseButton.MiddleButton or self.space:
            self.drag = ("pan", e.position())
            self.panned = True
            return
        if e.button() != Qt.MouseButton.LeftButton:
            return
        i = self.hit(mm)
        if i is None:
            z = w.addzone.currentIndex()
            if w.editable(z):
                w.push()
                at = np.flatnonzero(w.zone == z)
                k = at[-1] + 1 if len(at) else len(w.pts)
                w.pts = np.insert(w.pts, k, mm, 0)
                w.zone = np.insert(w.zone, k, z)
                w.ports = np.insert(w.ports, k, w.portbox[z].currentIndex())
                w.sel = {int(k)}
                w.refresh()
            return
        if e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            w.sel ^= {i}
        elif i not in w.sel:
            w.sel = {i}
        w.push()
        self.drag = ("move", mm)

    def mouseMoveEvent(self, e):
        w, mm = self.win, self.to_mm(e.position())
        w.mouse = mm
        if self.drag and self.drag[0] == "pan":
            self.off += e.position() - self.drag[1]
            self.drag = ("pan", e.position())
        elif self.drag and w.sel:
            w.pts[list(w.sel)] += mm - self.drag[1]
            self.drag = ("move", mm)
        i = self.hit(mm)
        self.setToolTip("" if i is None else f"Port {w.ports[i] + 1}, index {int((w.ports[:i] == w.ports[i]).sum()) + 1}")

    def mouseReleaseEvent(self, e):
        self.drag = None

    def keyPressEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space, self.panned = True, False

    def keyReleaseEvent(self, e):
        if e.key() == Qt.Key.Key_Space and not e.isAutoRepeat():
            self.space = False
            if not self.panned:
                self.win.toggle_play()


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("PixelLED Studio Pro")
        self.resize(1400, 850)
        self.polys, self.pts, self.zone, self.ports = [], np.zeros((0, 2)), np.zeros(0, int), np.zeros(0, int)
        self.colors, self.sel = np.zeros((0, 3), np.uint8), set()
        self.undos, self.redos, self.mouse = [], [], (0, 0)
        self.t, self.playing, self.media_path = 0.0, True, ""
        self.engine, self.canvas = EffectsEngine(), Canvas(self)
        self.setCentralWidget(self.canvas)
        self.build_ui()
        self.clock = QElapsedTimer()
        self.clock.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)

    # ---------- UI ----------
    def spin(self, lo, hi, val):
        s = QSpinBox()
        s.setRange(lo, hi)
        s.setValue(val)
        return s

    def combo(self, items):
        c = QComboBox()
        c.addItems(items)
        return c

    def check(self, text, on=True):
        c = QCheckBox(text)
        c.setChecked(on)
        return c

    def button(self, text, fn):
        b = QPushButton(text)
        b.clicked.connect(lambda: self.safe(fn))
        return b

    def dock(self, title, area):
        d, w = QDockWidget(title, self), QWidget()
        form = QFormLayout(w)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(w)
        d.setWidget(scroll)
        d.setMinimumWidth(280)
        self.addDockWidget(area, d)
        return form

    def build_ui(self):
        bar = self.addToolBar("Main")
        menus = {n: self.menuBar().addMenu(n) for n in ("File", "Edit", "Help")}

        def act(menu, text, key, fn, tool=False):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            a.triggered.connect(lambda: self.safe(fn))
            menus[menu].addAction(a)
            if tool:
                bar.addAction(a)

        act("File", "New", "Ctrl+N", self.new, True)
        act("File", "Import", "Ctrl+I", self.import_file, True)
        act("File", "Open project", "Ctrl+O", self.open, True)
        act("File", "Save project", "Ctrl+S", self.save, True)
        act("File", "Export", "Ctrl+E", self.export, True)
        act("Edit", "Undo", "Ctrl+Z", self.undo, True)
        act("Edit", "Redo", "Ctrl+Y", self.redo, True)
        act("Edit", "Delete selected", "Delete", lambda: self.remove(self.sel))
        act("Edit", "Clear LEDs", None, lambda: self.remove(range(len(self.pts))))
        act("Edit", "Auto-select port", None, self.auto_port)
        act("Help", "How to use", "F1", self.help, True)
        self.controller, self.chip, self.order = self.combo(CONTROLLERS), self.combo(CHIPS), self.combo(ORDERS)
        for w in (self.controller, self.chip, self.order):
            bar.addWidget(w)

        left = self.dock("Mapping and layers", Qt.DockWidgetArea.LeftDockWidgetArea)
        self.show = [self.check(f"Show {z}") for z in ZONES]
        self.lock = [self.check(f"Lock {z}", False) for z in ZONES]
        self.guide = self.check("Show vector guide")
        for w in (*self.show, *self.lock, self.guide):
            left.addRow(w)
        self.spacing, self.offset = self.spin(3, 500, 20), self.spin(-200, 200, 6)
        self.path_order = self.combo(["Snake", "Zig-Zag", "Continuous"])
        left.addRow("LED spacing (mm)", self.spacing)
        left.addRow("Inward offset (mm)", self.offset)
        left.addRow("Inner wiring", self.path_order)
        left.addRow(self.button("Auto-map", self.auto_map))
        self.portbox = [self.combo([f"Port {i + 1}" for i in range(8)]) for _ in ZONES]
        for name, box in zip(ZONES, self.portbox):
            left.addRow(name, box)
        left.addRow(self.button("Assign ports", self.assign))
        self.addzone = self.combo(ZONES)
        left.addRow("Click adds to", self.addzone)
        self.wiring, self.numbers = self.check("Wiring lines"), self.check("Port and index numbers")
        left.addRow(self.wiring)
        left.addRow(self.numbers)
        self.ma = self.spin(5, 200, 60)
        left.addRow("mA per LED (full)", self.ma)
        self.volts = self.combo(["5", "12"])
        left.addRow("Supply volts", self.volts)
        self.stats = QLabel()
        left.addRow(self.stats)

        right = self.dock("Effects", Qt.DockWidgetArea.RightDockWidgetArea)
        self.fx = []
        for z, name in enumerate(ZONES):
            right.addRow(QLabel(f"<b>{name}</b>"))
            f = {"fx": self.combo(EFFECTS), "speed": self.spin(1, 60, 30), "trail": self.spin(1, 200, 12),
                 "dir": self.combo(["Forward / CW", "Reverse / CCW"])}
            f["fx"].setCurrentIndex(0 if z == 0 else 2)
            for key, label in (("fx", "Effect"), ("speed", "Speed"), ("trail", "Trail"), ("dir", "Direction")):
                right.addRow(label, f[key])
            for key, label, col in (("c1", "Primary", "#ffffff" if z == 0 else "#00d4ff"), ("c2", "Secondary", "#ffb800")):
                b = QPushButton(col)
                b.clicked.connect(lambda _, b=b: self.pick(b))
                f[key] = b
                right.addRow(label, b)
            self.fx.append(f)
        self.bright, self.fps, self.frames = self.spin(0, 100, 100), self.spin(1, 60, 30), self.spin(1, 3000, 150)
        right.addRow("Brightness %", self.bright)
        right.addRow("Export FPS", self.fps)
        right.addRow("Loop frames", self.frames)
        right.addRow(self.button("Play / Pause (Space)", self.toggle_play))
        right.addRow(self.button("Load overlay media", self.load_media))

    def safe(self, fn):
        try:
            fn()
        except Exception as e:
            traceback.print_exc()
            QMessageBox.critical(self, "PixelLED Studio Pro", str(e))

    def pick(self, b):
        c = QColorDialog.getColor(QColor(b.text()), self)
        if c.isValid():
            self.push()
            b.setText(c.name())

    # ---------- state and undo ----------
    def settings(self):
        return [{k: (w.text() if k in ("c1", "c2") else w.currentText() if k == "fx" else
                     (1 if w.currentIndex() == 0 else -1) if k == "dir" else w.value()) for k, w in f.items()} for f in self.fx]

    def state(self):
        return {"polys": [p.tolist() for p in self.polys], "pts": self.pts.tolist(), "zone": self.zone.tolist(),
                "ports": self.ports.tolist(), "fx": self.settings(), "controller": self.controller.currentText(),
                "chip": self.chip.currentText(), "order": self.order.currentText(), "media": self.media_path}

    def apply(self, s):
        self.polys = [np.array(p) for p in s["polys"]]
        self.pts = np.array(s["pts"], float).reshape(-1, 2)
        self.zone, self.ports = np.array(s["zone"], int), np.array(s["ports"], int)
        for f, c in zip(self.fx, s["fx"]):
            f["fx"].setCurrentText(c["fx"])
            f["speed"].setValue(c["speed"])
            f["trail"].setValue(c["trail"])
            f["dir"].setCurrentIndex(0 if c["dir"] == 1 else 1)
            f["c1"].setText(c["c1"])
            f["c2"].setText(c["c2"])
        for box, key in ((self.controller, "controller"), (self.chip, "chip"), (self.order, "order")):
            box.setCurrentText(s[key])
        self.sel = set()
        self.refresh()

    def push(self):
        """Snapshot before a change. Covers LED edits, mapping, ports and colours."""
        self.undos = (self.undos + [self.state()])[-60:]
        self.redos.clear()

    def undo(self):
        if self.undos:
            self.redos.append(self.state())
            self.apply(self.undos.pop())

    def redo(self):
        if self.redos:
            self.undos.append(self.state())
            self.apply(self.redos.pop())

    def editable(self, z):
        return self.show[z].isChecked() and not self.lock[z].isChecked()

    def refresh(self):
        self.colors = self.engine.render(self.pts, self.zone, self.settings(), self.t, self.bright.value() / 100)

    # ---------- actions ----------
    def new(self):
        self.push()
        self.polys, self.pts, self.zone, self.ports, self.sel = [], np.zeros((0, 2)), np.zeros(0, int), np.zeros(0, int), set()
        self.refresh()

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import", "", "Artwork (*.dxf *.svg *.png *.jpg *.jpeg)")
        if not path:
            return
        width = None
        if not path.lower().endswith(".dxf"):
            width, ok = QInputDialog.getInt(self, "Real size", "Artwork width (mm):", 600, 10, 20000)
            if not ok:
                return
        polys = VectorImporter.load(path, width)
        if not polys:
            raise ValueError("No outlines found in that file.")
        self.new()
        self.polys = polys
        self.canvas.fit()

    def auto_map(self):
        pts, zone = PixelMapper.auto_map(self.polys, self.spacing.value(), self.offset.value(), self.path_order.currentText())
        self.push()
        self.pts, self.zone, self.sel = pts, zone, set()
        self.ports = np.zeros(len(pts), int)
        self.assign(record=False)
        self.canvas.fit()

    def assign(self, record=True):
        if record:
            self.push()
        n = CONTROLLERS[self.controller.currentText()][0]
        for z in (0, 1):
            self.ports[self.zone == z] = min(self.portbox[z].currentIndex(), n - 1)
        self.refresh()

    def auto_port(self):
        """Fill ports in wiring order up to the per-port limit."""
        n, limit = CONTROLLERS[self.controller.currentText()]
        if len(self.pts) > n * limit:
            raise ValueError("Too many LEDs for this controller.")
        self.push()
        self.ports = np.arange(len(self.pts)) // limit
        self.refresh()

    def remove(self, ids):
        keep = np.ones(len(self.pts), bool)
        keep[[i for i in ids if self.editable(self.zone[i])]] = False
        self.push()
        self.pts, self.zone, self.ports, self.sel = self.pts[keep], self.zone[keep], self.ports[keep], set()
        self.refresh()

    def toggle_play(self):
        self.playing = not self.playing

    def load_media(self):
        path, _ = QFileDialog.getOpenFileName(self, "Overlay", "", "Media (*.mp4 *.avi *.jpg *.png)")
        if path:
            self.engine.load_media(path)
            self.media_path = path

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save", "sign.plp", "Project (*.plp)")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                json.dump(self.state(), f)

    def open(self):
        path, _ = QFileDialog.getOpenFileName(self, "Open", "", "Project (*.plp)")
        if path:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            self.push()
            self.apply(data)
            self.media_path = data.get("media", "")
            if os.path.isfile(self.media_path):
                self.engine.load_media(self.media_path)
            self.canvas.fit()

    def check_limits(self):
        n, limit = CONTROLLERS[self.controller.currentText()]
        if not len(self.pts):
            raise ValueError("There are no LEDs to export.")
        if self.ports.max() >= n or np.bincount(self.ports).max() > limit:
            raise ValueError(f"This controller allows {n} port(s) of {limit} LEDs. Use Edit > Auto-select port.")
        return n

    def images(self, frames, width):
        """Exact LED animation on black, without guides or overlays."""
        lo, size = self.pts.min(0), np.maximum(np.ptp(self.pts, axis=0), 1)
        m = 20
        k = (width - 2 * m) / size[0]
        height = (int(size[1] * k) + 2 * m + 1) // 2 * 2
        r = max(2, int(self.spacing.value() * k * 0.28))
        at = np.int32((self.pts - lo) * k + m)
        for rgb in frames:
            img = np.zeros((height, width, 3), np.uint8)
            for p, c in zip(at, rgb):
                cv2.circle(img, (int(p[0]), int(p[1])), r, tuple(int(v) for v in c), -1, cv2.LINE_AA)
            yield img

    def export(self):
        dlg = QDialog(self)
        dlg.setWindowTitle("Export")
        form = QFormLayout(dlg)
        boxes = {k: self.check(k, k == "mp4") for k in ("led", "mp4", "avi", "avif", "swf")}
        boxes["led"].setText("led (experimental, unverified)")
        for b in boxes.values():
            form.addRow(b)
        width, number = self.spin(200, 3840, 1280), self.spin(0, 15, 0)
        width.setSingleStep(2)
        form.addRow("Video width", width)
        form.addRow("Program number (00_1.led)", number)
        form.addRow(QLabel("Format the SD card as FAT32. Name programs 00_1, 01_1, ..."))
        ok = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        ok.accepted.connect(dlg.accept)
        ok.rejected.connect(dlg.reject)
        form.addRow(ok)
        if not dlg.exec():
            return
        n_ports = self.check_limits()
        chosen = [k for k, b in boxes.items() if b.isChecked()]
        folder = QFileDialog.getExistingDirectory(self, "Export folder") if chosen else ""
        if not folder:
            return
        count, fps, cfg = self.frames.value(), self.fps.value(), self.settings()
        frames = lambda: (self.engine.render(self.pts, self.zone, cfg, i / fps, self.bright.value() / 100) for i in range(count))
        bar = QProgressDialog("Exporting...", None, 0, len(chosen), self)
        bar.setWindowModality(Qt.WindowModality.WindowModal)
        bar.setMinimumDuration(0)
        done, failed = [], []
        for step, kind in enumerate(chosen):
            bar.setValue(step)
            QApplication.processEvents()
            name = f"{number.value():02d}_1.led" if kind == "led" else f"sign.{kind}"
            path, part = os.path.join(folder, name), os.path.join(folder, "_part_" + name)
            try:
                if kind == "led":
                    ControllerExporter.led(part, frames(), self.ports, n_ports, self.chip.currentText(), self.order.currentText(), fps, count)
                else:
                    images = self.images(frames(), width.value() // 2 * 2)
                    if kind in ("mp4", "avi"):
                        ControllerExporter.video(part, images, fps, "mp4v" if kind == "mp4" else "MJPG")
                    else:
                        getattr(ControllerExporter, kind)(part, images, fps)
                ControllerExporter.verify(part)
                os.replace(part, path)
                done.append(name)
            except Exception as e:
                failed.append(f"{name}: {e}")
                if os.path.exists(part):
                    os.remove(part)
        bar.setValue(len(chosen))
        QMessageBox.information(self, "Export", "\n".join(["Saved: " + (", ".join(done) or "nothing"), *failed]))

    def help(self):
        QMessageBox.information(self, "How to Use PixelLED Studio Pro",
            "1. Import DXF, SVG or an image (Ctrl+I).\n2. Set spacing and offset, then Auto-map.\n"
            "3. Assign ports (or Edit > Auto-select port).\n4. Pick an effect for each zone.\n"
            "5. Export (Ctrl+E). For playback, import the AVI into LEDEdit and export .led from there; "
            "the built-in .led is experimental.\n\n"
            "Click empty space: add LED. Drag: move. Shift+click: multi-select. Wheel: zoom. "
            "Middle or Space+drag: pan.\n\nCtrl+N New, Ctrl+O Open, Ctrl+S Save, Ctrl+Z / Ctrl+Y Undo / Redo, "
            "Space Play, Delete Remove, F1 Help")

    def tick(self):
        dt = self.clock.restart() / 1000
        if self.playing:
            self.t = (self.t + dt) % (self.frames.value() / self.fps.value())
        self.safe_render()
        n = len(self.pts)
        counts = np.bincount(self.ports, minlength=8)
        amps = n * self.ma.value() / 1000 * self.bright.value() / 100
        self.stats.setText(f"Total LEDs: {n}\n" + "\n".join(f"Port {i + 1}: {c}" for i, c in enumerate(counts) if c)
                           + f"\nMax current: {amps:.1f} A\nPower: {amps * int(self.volts.currentText()):.0f} W")
        self.statusBar().showMessage(
            f"{self.controller.currentText()} | Zoom {self.canvas.zoom * 100:.0f}% | {1 / max(dt, .001):.0f} FPS | "
            f"X {self.mouse[0]:.0f} Y {self.mouse[1]:.0f} mm | Undo {len(self.undos)} Redo {len(self.redos)}")
        self.canvas.update()

    def safe_render(self):
        try:
            self.refresh()
        except Exception as e:
            self.timer.stop()
            QMessageBox.critical(self, "Preview stopped", str(e))


STYLE = """QWidget{background:#1E1E22;color:#eee} QMainWindow,QScrollArea{background:#121214}
QPushButton,QComboBox,QSpinBox{border:1px solid #2A2A30;padding:4px} QPushButton:hover{border-color:#00D4FF}
QMenu::item:selected,QMenuBar::item:selected{background:#2A2A30;color:#FFB800}"""

if __name__ == "__main__":
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    win = MainWindow()
    win.show()
    sys.exit(app.exec())
