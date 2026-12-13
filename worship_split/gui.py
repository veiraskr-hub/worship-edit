"""WorshipSplit Mac 앱 화면 (PySide6).

1) 라이브 영상(OBS 녹화본)을 끌어다 놓기
2) BBC Score에서 세트리스트 가져오기 (또는 곡 이름 직접 넣기)
3) 분석 → 곡·설교 구간 표 (시작·끝 고치기, 듣기)
4) MP3로 저장 → 영상 옆 '<영상 이름> 오디오' 폴더
"""
from __future__ import annotations

import os
import subprocess
import sys
import traceback

import numpy as np

from PySide6.QtCore import QObject, Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QFileDialog, QGroupBox, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QPlainTextEdit, QDialog, QDialogButtonBox, QProgressBar, QPushButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from worship_edit.media import duration

from . import pipeline as P
from .export import export, file_names, parse_tc, tc
from .identify import Segment

APP = "WorshipSplit"
VIDEO_EXT = (".mp4", ".mov", ".mkv", ".flv", ".m4v", ".ts", ".m4a", ".mp3", ".wav")


class Worker(QObject):
    progress = Signal(str, float)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, fn):
        super().__init__()
        self.fn = fn

    def run(self):
        try:
            self.done.emit(self.fn(lambda st, f: self.progress.emit(st, float(f))))
        except Exception as e:
            self.failed.emit(f"{e}\n\n{traceback.format_exc()}")


class DropBox(QLabel):
    dropped = Signal(str)

    def __init__(self):
        super().__init__("라이브 영상 파일을 여기에 끌어다 놓으세요\n(OBS 녹화본 .mp4 / .mov / .mkv)")
        self.setAlignment(Qt.AlignCenter)
        self.setAcceptDrops(True)
        self.setMinimumHeight(90)
        self.setFont(QFont("", 15))
        self.setStyleSheet("QLabel { border: 2px dashed #999; border-radius: 10px; padding: 12px; }")

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if p.lower().endswith(VIDEO_EXT):
                self.dropped.emit(p)
                return
        QMessageBox.warning(self, APP, "영상 파일(.mp4, .mov, .mkv …)을 넣어 주세요.")

    def mousePressEvent(self, e):
        p, _ = QFileDialog.getOpenFileName(self, "라이브 영상 고르기", os.path.expanduser("~/Movies"),
                                           "영상 (*.mp4 *.mov *.mkv *.flv *.m4v *.ts)")
        if p:
            self.dropped.emit(p)


COLS = ["저장", "구분", "이름", "시작", "끝", "길이", "메모"]


class Main(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("WorshipSplit — 예배 실황에서 찬양·설교 음성 나누기")
        self.resize(980, 860)
        self.video: str | None = None
        self.length = 0.0
        self.segs: list[Segment] = []
        self.thread = None
        self.player = None
        self.stop_at = None
        self.lib = P.load_library()
        self.sheets: dict[str, list[str]] = {}

        root = QWidget(); self.setCentralWidget(root)
        lay = QVBoxLayout(root)

        self.drop = DropBox()
        self.drop.dropped.connect(self.open_video)
        lay.addWidget(self.drop)

        # setlist
        box = QGroupBox("Setlist (부른 순서)")
        bl = QVBoxLayout(box)
        self.setlist = QListWidget()
        self.setlist.setDragDropMode(QAbstractItemView.InternalMove)
        self.setlist.setMaximumHeight(170)
        bl.addWidget(self.setlist)
        row = QHBoxLayout()
        b = QPushButton("BBC Score에서 가져오기"); b.clicked.connect(self.from_bbc); row.addWidget(b)
        b = QPushButton("곡 이름 붙여넣기…"); b.clicked.connect(self.paste_titles); row.addWidget(b)
        b = QPushButton("곡 추가…"); b.clicked.connect(self.add_title); row.addWidget(b)
        b = QPushButton("빼기"); b.clicked.connect(self.remove_title); row.addWidget(b)
        row.addStretch()
        bl.addLayout(row)
        tip = QLabel("BBC Score에서 가져오면 악보의 가사 글자를 읽어(OCR) 실황 하단 자막과 맞춰 곡을 가려내요. "
                     "setlist 순서가 실제와 달라도 바로잡아요. 악보가 없는 곡은 가사 보관함(WorshipEdit과 같이 씀)이나 곡 이름으로 찾아요.")
        tip.setWordWrap(True); tip.setStyleSheet("color: gray")
        bl.addWidget(tip)
        lay.addWidget(box)

        row = QHBoxLayout()
        self.chk_trans = QCheckBox("설교 받아쓰기(텍스트)도 만들기 — 몇 분 더 걸려요")
        row.addWidget(self.chk_trans)
        row.addStretch()
        self.btn_go = QPushButton("구간 찾기")
        self.btn_go.setDefault(True)
        self.btn_go.clicked.connect(self.analyze)
        self.btn_go.setEnabled(False)
        row.addWidget(self.btn_go)
        lay.addLayout(row)

        self.status = QLabel("")
        lay.addWidget(self.status)
        self.bar = QProgressBar(); self.bar.setRange(0, 1000); self.bar.hide()
        lay.addWidget(self.bar)

        # 결과 표
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels(COLS)
        h = self.table.horizontalHeader()
        for c, mode in enumerate([QHeaderView.ResizeToContents, QHeaderView.ResizeToContents, QHeaderView.Stretch,
                                  QHeaderView.ResizeToContents, QHeaderView.ResizeToContents,
                                  QHeaderView.ResizeToContents, QHeaderView.Stretch]):
            h.setSectionResizeMode(c, mode)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.cellDoubleClicked.connect(lambda r, c: self.play(r, False) if c not in (2, 3, 4) else None)
        self.table.itemChanged.connect(self._edited)
        lay.addWidget(self.table, 1)

        row = QHBoxLayout()
        for text, fn in (("▶ 시작 듣기", lambda: self.play(self.table.currentRow(), False)),
                         ("▶ 끝 듣기", lambda: self.play(self.table.currentRow(), True)),
                         ("■ 멈춤", self.stop),
                         ("구간 추가", self.add_row),
                         ("구간 지우기", self.del_row)):
            b = QPushButton(text); b.clicked.connect(fn); row.addWidget(b)
        row.addStretch()
        self.btn_save = QPushButton("MP3로 저장")
        self.btn_save.clicked.connect(self.save)
        self.btn_save.setEnabled(False)
        row.addWidget(self.btn_save)
        self.btn_open = QPushButton("폴더 열기")
        self.btn_open.clicked.connect(self.open_out)
        self.btn_open.setEnabled(False)
        row.addWidget(self.btn_open)
        lay.addLayout(row)
        tip = QLabel("시작·끝은 ‘분:초’로 고칠 수 있어요 (예: 13:25, 1:10:31). 줄을 두 번 누르면 그 구간 처음부터 들려줘요.")
        tip.setStyleSheet("color: gray")
        lay.addWidget(tip)

    # ── 영상 ──
    def open_video(self, path: str):
        try:
            self.length = duration(path)
        except Exception as e:
            QMessageBox.critical(self, APP, f"영상을 읽지 못했어요.\n{e}")
            return
        self.video = path
        self.date = P.video_date(path)
        self.drop.setText(f"{os.path.basename(path)}\n길이 {tc(self.length)}" + (f" · 날짜 {self.date}" if self.date else "")
                          + "\n(다른 영상은 다시 끌어다 놓기)")
        self.btn_go.setEnabled(True)
        self.segs = []; self._fill()
        self.btn_save.setEnabled(False); self.btn_open.setEnabled(os.path.isdir(P.out_dir(path)))
        if self.player:
            self.player.stop(); self.player.setSource(QUrl.fromLocalFile(path))

    # ── setlist ──
    def titles(self) -> list[str]:
        return [self.setlist.item(i).data(Qt.UserRole) for i in range(self.setlist.count())]

    def set_titles(self, titles: list[str]):
        self.setlist.clear()
        self.lib = P.load_library()
        for t in titles:
            lib = bool(P.lyrics_for(t, self.lib))
            sheet = bool(self.sheets.get(t))
            mark = "✓ 악보" if sheet else ""
            if lib:
                mark = (mark + " · " if mark else "✓ ") + "가사 보관함"
            has = lib or sheet
            it = QListWidgetItem(f"{t}   {mark if has else '(악보·가사 없음 — 곡 이름과 순서로 찾음)'}")
            it.setData(Qt.UserRole, t)
            if not has:
                it.setForeground(QColor("gray"))
            self.setlist.addItem(it)

    def from_bbc(self):
        try:
            from .bbcscore import SetlistDialog
        except Exception as e:
            QMessageBox.critical(self, APP, f"BBC Score 창을 열지 못했어요.\n{e}")
            return
        d = SetlistDialog(self, getattr(self, "date", None))
        if d.exec() == QDialog.Accepted and d.titles:
            self.sheets = dict(d.sheets)
            self.set_titles(d.titles)
            n = sum(1 for t in d.titles if d.sheets.get(t))
            self.status.setText(f"BBC Score: {d.picked.get('weekLabel') or d.picked.get('date')} — {len(d.titles)}곡, 악보 {n}곡"
                                " (‘구간 찾기’ 때 악보 가사를 읽어요)")

    def paste_titles(self):
        d = QDialog(self); d.setWindowTitle("곡 이름 붙여넣기"); d.resize(420, 360)
        l = QVBoxLayout(d)
        l.addWidget(QLabel("한 줄에 한 곡씩, 부른 순서대로"))
        ed = QPlainTextEdit("\n".join(self.titles())); l.addWidget(ed)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(d.accept); bb.rejected.connect(d.reject); l.addWidget(bb)
        if d.exec() == QDialog.Accepted:
            ts = [x.strip(" \t-·•0123456789.)") for x in ed.toPlainText().splitlines()]
            self.set_titles([t for t in ts if t])

    def add_title(self):
        names = sorted({s.title for s in self.lib.values() if s.title})
        t, ok = QInputDialog.getItem(self, APP, "곡 이름 (가사 보관함에서 고르거나 직접 쓰기)", names, 0, True)
        if ok and t.strip():
            self.set_titles(self.titles() + [t.strip()])

    def remove_title(self):
        r = self.setlist.currentRow()
        if r >= 0:
            ts = self.titles(); ts.pop(r); self.set_titles(ts)

    # ── 분석 ──
    def _run(self, fn, done):
        self.btn_go.setEnabled(False); self.btn_save.setEnabled(False)
        self.bar.show(); self.bar.setValue(0)
        self.thread = QThread()
        self.worker = Worker(fn)
        self.worker.moveToThread(self.thread)
        self.thread.started.connect(self.worker.run)
        self.worker.progress.connect(self._progress)
        self.worker.done.connect(done)
        self.worker.failed.connect(self._failed)
        self.worker.done.connect(self.thread.quit)
        self.worker.failed.connect(self.thread.quit)
        self.thread.start()

    def _progress(self, stage, f):
        self.status.setText(stage)
        self.bar.setValue(int(max(0.0, min(1.0, f)) * 1000))

    def _failed(self, msg):
        self.bar.hide()
        self.btn_go.setEnabled(bool(self.video)); self.btn_save.setEnabled(bool(self.segs))
        self.status.setText("오류")
        QMessageBox.critical(self, APP, msg[:2000])

    def analyze(self):
        if not self.video:
            return
        titles = self.titles()
        if not titles and QMessageBox.question(
                self, APP, "setlist가 비어 있어요. 실황 하단 자막만으로 곡을 나눌까요?\n(곡 이름은 첫 가사 줄로 붙여요)") != QMessageBox.Yes:
            return
        video, sheets = self.video, {t: list(self.sheets.get(t, [])) for t in titles}
        self._run(lambda say: P.analyze(video, titles, say, sheets), self._analyzed)

    def _analyzed(self, segs):
        self.bar.hide()
        self.segs = segs
        self._fill()
        self.btn_go.setEnabled(True); self.btn_save.setEnabled(True)
        n_song = sum(1 for s in segs if s.kind == "song" and s.length > 0)
        has_sermon = any(s.kind == "sermon" for s in segs)
        check = sum(1 for s in segs if s.note)
        self.status.setText(f"찬양 {n_song}곡" + (" · 설교 1" if has_sermon else " · 설교를 찾지 못함")
                            + (f" · 확인할 곳 {check}" if check else "") + " — 듣고 고친 뒤 ‘MP3로 저장’을 눌러 주세요.")

    # ── 표 ──
    def _fill(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.segs))
        for r, s in enumerate(self.segs):
            chk = QTableWidgetItem(); chk.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            chk.setCheckState(Qt.Checked if s.export and s.length > 0 else Qt.Unchecked)
            self.table.setItem(r, 0, chk)
            kind = QTableWidgetItem("설교" if s.kind == "sermon" else "찬양"); kind.setFlags(kind.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 1, kind)
            self.table.setItem(r, 2, QTableWidgetItem(s.title))
            self.table.setItem(r, 3, QTableWidgetItem(tc(s.start) if s.length > 0 else ""))
            self.table.setItem(r, 4, QTableWidgetItem(tc(s.end) if s.length > 0 else ""))
            ln = QTableWidgetItem(tc(s.length) if s.length > 0 else "—"); ln.setFlags(ln.flags() & ~Qt.ItemIsEditable)
            self.table.setItem(r, 5, ln)
            note = s.note or (f"첫 줄: {s.first_line}" if s.first_line and s.kind == "song" else "")
            nt = QTableWidgetItem(note); nt.setFlags(nt.flags() & ~Qt.ItemIsEditable)
            if s.note:
                nt.setForeground(QColor("#d9480f"))
            self.table.setItem(r, 6, nt)
        self.table.blockSignals(False)

    def _edited(self, item):
        r, c = item.row(), item.column()
        if r >= len(self.segs):
            return
        s = self.segs[r]
        if c == 0:
            s.export = item.checkState() == Qt.Checked
        elif c == 2:
            s.title = item.text().strip() or s.title
        elif c in (3, 4):
            try:
                v = max(0.0, min(self.length, parse_tc(item.text())))
            except ValueError:
                QMessageBox.warning(self, APP, "시간은 ‘분:초’로 써 주세요 (예: 13:25).")
                self._fill(); return
            if c == 3:
                s.start = v
            else:
                s.end = v
            if s.length > 0 and not s.export and s.note.startswith("찾지 못함"):
                s.export = True; s.note = ""
        self._fill()

    def add_row(self):
        r = self.table.currentRow()
        base = self.segs[r].end if 0 <= r < len(self.segs) else 0.0
        t, ok = QInputDialog.getText(self, APP, "구간 이름", text="찬양")
        if not ok:
            return
        seg = Segment("sermon" if t.strip() == "설교" else "song", t.strip() or "찬양", base, min(self.length, base + 240))
        self.segs.insert(r + 1 if r >= 0 else len(self.segs), seg)
        self.segs.sort(key=lambda s: (s.length <= 0, s.start))
        self._fill()
        self.btn_save.setEnabled(True)

    def del_row(self):
        r = self.table.currentRow()
        if 0 <= r < len(self.segs):
            self.segs.pop(r); self._fill()

    # ── 듣기 ──
    def _player(self):
        if self.player is None:
            from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
            self.player = QMediaPlayer(self); self.audio_out = QAudioOutput(self)
            self.player.setAudioOutput(self.audio_out)
            self.player.positionChanged.connect(self._tick)
            self.player.setSource(QUrl.fromLocalFile(self.video))
        return self.player

    def play(self, r: int, at_end: bool):
        if not self.video or not (0 <= r < len(self.segs)) or self.segs[r].length <= 0:
            return
        s = self.segs[r]
        pl = self._player()
        if at_end:
            pl.setPosition(int(max(s.start, s.end - 8) * 1000)); self.stop_at = s.end + 0.3
        else:
            pl.setPosition(int(s.start * 1000)); self.stop_at = None
        pl.play()

    def _tick(self, ms):
        if self.stop_at is not None and ms / 1000 >= self.stop_at:
            self.player.pause(); self.stop_at = None

    def stop(self):
        if self.player:
            self.player.pause()

    # ── 저장 ──
    def save(self):
        segs = [s for s in self.segs if s.export and s.length > 1]
        if not segs:
            QMessageBox.information(self, APP, "저장할 구간이 없어요 (‘저장’ 칸을 체크해 주세요).")
            return
        bad = [s.title for s in segs if s.end <= s.start]
        if bad:
            QMessageBox.warning(self, APP, f"끝이 시작보다 빠른 구간이 있어요: {', '.join(bad)}")
            return
        out = P.out_dir(self.video)
        names = file_names(segs)
        if QMessageBox.question(self, APP, f"아래 {len(segs)}개 파일을 저장할게요.\n\n" + "\n".join(names)
                                + f"\n\n저장 위치: {out}") != QMessageBox.Yes:
            return
        video, all_segs = self.video, list(self.segs)
        album = (f"{self.date} 예배" if getattr(self, "date", None) else os.path.splitext(os.path.basename(video))[0])
        want_txt = self.chk_trans.isChecked()

        def job(say):
            files = export(video, all_segs, out, album, progress=lambda f, n: say(f"MP3 저장 — {n}", f))
            sermon = next((s for s in all_segs if s.kind == "sermon" and s.export and s.length > 60), None)
            if want_txt and sermon:
                say("설교 받아쓰기 (Whisper)", 0.0)
                files.append(P.transcribe_sermon(video, sermon, os.path.join(out, "설교 받아쓰기.txt"),
                                                 progress=lambda f: say("설교 받아쓰기 (Whisper)", f)))
            return files
        self._run(job, self._saved)

    def _saved(self, files):
        self.bar.hide()
        self.btn_go.setEnabled(True); self.btn_save.setEnabled(True); self.btn_open.setEnabled(True)
        self.status.setText(f"저장했어요: 파일 {len(files)}개 + 시간표.txt")
        self.open_out()

    def open_out(self):
        if self.video and os.path.isdir(P.out_dir(self.video)):
            subprocess.run(["open", P.out_dir(self.video)] if sys.platform == "darwin" else ["xdg-open", P.out_dir(self.video)])


def selftest() -> int:
    """빌드된 앱 점검 (GitHub 빌드에서 실행)."""
    import numpy  # noqa: F401
    from worship_edit.media import ffmpeg_exe
    ok = {"ffmpeg": os.path.exists(ffmpeg_exe())}
    try:
        r = subprocess.run([ffmpeg_exe(), "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        ok["mp3"] = "libmp3lame" in r
    except Exception as e:
        ok["mp3"] = f"{e}"
    try:
        import pywhispercpp.model  # noqa: F401
        ok["whisper"] = True
    except Exception as e:
        ok["whisper"] = f"없음: {e}"
    app = QApplication.instance() or QApplication(sys.argv)
    try:
        from PySide6.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        from PySide6.QtMultimedia import QMediaPlayer  # noqa: F401
        ok["web"] = True
    except Exception as e:
        ok["web"] = f"없음: {e}"
    ok["sheet_ocr"] = _sheet_ocr_selftest()
    # 합성 신호로 음악/말 구분이 도는지
    import numpy as np
    from . import audio as A
    t = np.arange(A.SR * 40) / A.SR
    tone = 0.2 * np.sin(2 * np.pi * 220 * t) + 0.1 * np.sin(2 * np.pi * 330 * t)
    lab = A.classify(A.features(tone.astype(np.float32)))
    ok["classify"] = bool((lab == A.MUSIC).mean() > 0.8)
    Main()
    print("selftest", ok)
    return 0 if all(v is True for v in ok.values()) else 1


def _sheet_ocr_selftest():
    """흰 바탕에 음절마다 띄운 가사를 그려(악보처럼) PDF로 저장 → 읽기(pypdfium2 + OCR)가 되는지."""
    try:
        import tempfile
        from PIL import Image
        from PySide6.QtGui import QImage, QPainter
        from . import sheetocr as O
        img = QImage(1400, 300, QImage.Format_RGB888); img.fill(QColor(255, 255, 255))
        p = QPainter(img); f = QFont(); f.setPixelSize(44); p.setFont(f); p.setPen(QColor(0, 0, 0))
        p.drawText(40, 120, "주 의 자 비 가 내 려 와 나 를 덮 네"); p.drawText(40, 240, "G      D/F#      Em7"); p.end()
        a = np.frombuffer(img.constBits(), np.uint8).reshape(300, img.bytesPerLine())[:, :1400 * 3].reshape(300, 1400, 3)
        pdf = os.path.join(tempfile.mkdtemp(), "t.pdf")
        Image.fromarray(np.ascontiguousarray(a)).save(pdf)
        got = O.read_lines(pdf)
        ok = O.slide_score(["주의 자비가 내려와 나를 덮네"], O.sheet_bigrams(got)) > 0.6
        print("sheet_ocr", got, ok)
        return True if ok or sys.platform != "darwin" else f"못 읽음: {got}"
    except Exception as e:
        return f"실패: {e}"


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    w = Main()
    w.show()
    for a in sys.argv[1:]:
        if os.path.isfile(a) and a.lower().endswith(VIDEO_EXT):
            QTimer.singleShot(0, lambda a=a: w.open_video(a))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
