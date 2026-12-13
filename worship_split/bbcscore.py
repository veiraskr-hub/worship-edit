"""BBC Score(score.bridgech.kr)에서 세트리스트 가져오기.

BBC Score는 로그인(구글·카카오·네이버) 쿠키로 /api/setlists, /api/setlists/{token}을 연다.
앱 안의 작은 브라우저 창(QtWebEngine)에서 한 번 로그인하면 쿠키가 남아서, 다음부터는 바로 목록이 뜬다.
서버 호출은 그 브라우저 페이지 안에서 fetch로 한다 (쿠키를 꺼내 쓰지 않음).

- 목록 항목: {token, date, weekLabel, title, label, songNames}
- 상세: {songs: [{name, structure, sheets}]}   (메들리는 이름을 '+'·'&'로 이음)
"""
from __future__ import annotations

import json
import os
from urllib.parse import quote

from PySide6.QtCore import QTimer, QUrl, Signal
from PySide6.QtWidgets import (QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
                               QStackedWidget, QVBoxLayout, QWidget)

BASE = "https://score.bridgech.kr"
PROFILE_DIR = os.path.expanduser("~/Library/Application Support/WorshipSplit/bbcscore")
SHEET_DIR = os.path.expanduser("~/Library/Application Support/WorshipSplit/sheets")
SAFARI_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/18.1 Safari/605.1.15")


def item_label(it: dict) -> str:
    head = it.get("weekLabel") or it.get("date") or ""
    if it.get("title") and it.get("title") != head:
        head += f" · {it['title']}"
    if it.get("label"):
        head += f" [{it['label']}]"
    names = it.get("songNames") or []
    return head + (f"\n    {', '.join(names)}" if names else "")


def pick_index(items: list[dict], date: str | None) -> int:
    """영상 날짜와 같은 세트리스트, 없으면 그 날짜 이전 가장 가까운 것, 없으면 맨 위."""
    if not items:
        return -1
    if date:
        for k, it in enumerate(items):
            if (it.get("date") or "")[:10] == date:
                return k
        before = [(it.get("date") or "", k) for k, it in enumerate(items) if (it.get("date") or "") and it["date"][:10] <= date]
        if before:
            return max(before)[1]
    return 0


class SetlistDialog(QDialog):
    """끝나면 self.titles(곡 이름 목록), self.sheets({곡 이름: [악보 파일 경로]}), self.picked(목록 항목).
    악보 파일은 가사 읽기(OCR)에 쓴다. 같은 악보(같은 버전)는 다시 받지 않는다."""
    loaded = Signal(list)

    def __init__(self, parent=None, date: str | None = None):
        super().__init__(parent)
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.setWindowTitle("BBC Score에서 세트리스트 가져오기")
        self.resize(760, 720)
        self.date = date
        self.titles: list[str] = []
        self.sheets: dict[str, list[str]] = {}
        self.picked: dict | None = None
        self.items: list[dict] = []
        self._pending = None

        os.makedirs(PROFILE_DIR, exist_ok=True)
        self.profile = QWebEngineProfile("WorshipSplit", self)
        self.profile.setPersistentStoragePath(PROFILE_DIR)
        self.profile.setCachePath(os.path.join(PROFILE_DIR, "cache"))
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.ForcePersistentCookies)
        self.profile.setHttpUserAgent(SAFARI_UA)
        self.view = QWebEngineView()
        self.view.setPage(QWebEnginePage(self.profile, self.view))
        self.view.loadFinished.connect(self._on_load)

        lay = QVBoxLayout(self)
        self.msg = QLabel("BBC Score에 연결하는 중…")
        self.msg.setWordWrap(True)
        lay.addWidget(self.msg)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.stack.addWidget(self.view)
        lp = QWidget(); ll = QVBoxLayout(lp); ll.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.itemDoubleClicked.connect(lambda *_: self._use())
        ll.addWidget(self.list)
        self.stack.addWidget(lp)

        row = QHBoxLayout()
        self.relogin = QPushButton("로그인 화면 보기")
        self.relogin.clicked.connect(self._show_web)
        self.reload = QPushButton("세트리스트 불러오기")
        self.reload.clicked.connect(self._fetch_list)
        self.use = QPushButton("이 세트리스트 쓰기")
        self.use.setDefault(True)
        self.use.clicked.connect(self._use)
        cancel = QPushButton("닫기")
        cancel.clicked.connect(self.reject)
        row.addWidget(self.relogin); row.addWidget(self.reload); row.addStretch(); row.addWidget(cancel); row.addWidget(self.use)
        lay.addLayout(row)
        self.use.setEnabled(False)
        self.view.load(QUrl(BASE + "/"))

    # ── 페이지 안에서 fetch ──
    def _js_fetch(self, path: str, done, blob: bool = False):
        """페이지에서 fetch(path) → done(status, data). 결과는 0.3초마다 확인.
        blob=True면 data는 (mime, base64 글자)."""
        if blob:
            js = ("window.__ws=null;fetch(%s,{credentials:'same-origin'}).then(r=>r.blob().then(b=>{"
                  "const fr=new FileReader();fr.onload=()=>{window.__ws=JSON.stringify({s:r.status,t:'',b:fr.result})};"
                  "fr.readAsDataURL(b);}))"
                  ".catch(e=>{window.__ws=JSON.stringify({s:0,t:String(e)})});") % json.dumps(path)
        else:
            js = ("window.__ws=null;fetch(%s,{credentials:'same-origin'})"
                  ".then(r=>r.text().then(t=>{window.__ws=JSON.stringify({s:r.status,t:t})}))"
                  ".catch(e=>{window.__ws=JSON.stringify({s:0,t:String(e)})});") % json.dumps(path)
        self.view.page().runJavaScript(js)
        tries = {"n": 0}

        def poll():
            def got(v):
                if v:
                    d = json.loads(v)
                    if blob:
                        b = d.get("b") or ""
                        head, _, data = b.partition(",")
                        done(d["s"], (head[5:].split(";")[0], data))
                        return
                    try:
                        data = json.loads(d["t"])
                    except Exception:
                        data = d["t"]
                    done(d["s"], data)
                elif tries["n"] < (400 if blob else 80):
                    tries["n"] += 1
                    QTimer.singleShot(300, poll)
                else:
                    done(0, "응답이 없어요")
            self.view.page().runJavaScript("window.__ws", got)
        QTimer.singleShot(300, poll)

    def _on_load(self, ok: bool):
        url = self.view.url()
        if url.host() == "score.bridgech.kr":
            self._fetch_list(quiet=True)
        else:
            self.msg.setText("로그인해 주세요. 로그인이 끝나면 저절로 세트리스트 목록이 떠요.")

    def _fetch_list(self, quiet: bool = False):
        if self.view.url().host() != "score.bridgech.kr":
            self.view.load(QUrl(BASE + "/"))
            return
        self.msg.setText("세트리스트를 불러오는 중…")
        self._js_fetch("/api/setlists", lambda s, d: self._got_list(s, d, quiet))

    def _got_list(self, status, data, quiet):
        if status == 401:
            self._show_web()
            self.msg.setText("BBC Score에 로그인해 주세요 (구글·카카오·네이버). 로그인이 끝나면 저절로 목록이 떠요.")
            return
        if status != 200 or not isinstance(data, dict):
            self.msg.setText(f"세트리스트를 불러오지 못했어요 ({status}). 인터넷 연결을 확인하고 ‘세트리스트 불러오기’를 눌러 주세요.")
            return
        self.items = [it for it in data.get("items", []) if it.get("token")]
        self.list.clear()
        for it in self.items:
            QListWidgetItem(item_label(it), self.list)
        k = pick_index(self.items, self.date)
        if k >= 0:
            self.list.setCurrentRow(k)
            self.list.scrollToItem(self.list.item(k))
        self.stack.setCurrentIndex(1)
        self.use.setEnabled(bool(self.items))
        hint = f" 영상 날짜({self.date})에 맞는 것을 골라 두었어요." if self.date and k >= 0 and (self.items[k].get('date') or '')[:10] == self.date else ""
        self.msg.setText(f"세트리스트 {len(self.items)}개.{hint} 고른 뒤 ‘이 세트리스트 쓰기’를 눌러 주세요.")

    def _show_web(self):
        self.stack.setCurrentIndex(0)
        self.use.setEnabled(False)

    def _use(self):
        r = self.list.currentRow()
        if r < 0 or r >= len(self.items):
            return
        it = self.items[r]
        self.msg.setText("곡 목록을 받는 중…")
        self.use.setEnabled(False)

        def got(status, data):
            self.use.setEnabled(True)
            songs = data.get("songs") if status == 200 and isinstance(data, dict) else None
            if songs:
                self.titles = [s.get("name", "").strip() for s in songs if s.get("name", "").strip()]
            else:
                self.titles = list(it.get("songNames") or [])
            if not self.titles:
                self.msg.setText("이 세트리스트에 곡이 없어요.")
                return
            self.picked = it
            todo = []
            for sg in songs or []:
                name = sg.get("name", "").strip()
                for sh in sg.get("sheets") or []:
                    if sh.get("url"):
                        todo.append((name, sh))
            self._download(todo)
        self._js_fetch(f"/api/setlists/{quote(str(it['token']), safe='')}", got)

    # ── 악보 파일 받기 (가사 읽기용) ──
    def _download(self, todo: list):
        os.makedirs(SHEET_DIR, exist_ok=True)
        self.use.setEnabled(False)
        total = len(todo)

        def step():
            if not todo:
                self.accept()
                return
            name, sh = todo.pop(0)
            self.msg.setText(f"악보 받는 중 ({total - len(todo)}/{total}) — {name}")
            key = f"{sh.get('id', 'x')}_{sh.get('version', 0)}"
            have = [os.path.join(SHEET_DIR, f) for f in os.listdir(SHEET_DIR)
                    if f.startswith(key + ".") and not f.endswith(".txt")]
            if have:
                self.sheets.setdefault(name, []).append(have[0])
                QTimer.singleShot(0, step)
                return

            def got(status, data):
                if status == 200 and data and data[1]:
                    import base64
                    mime = data[0] or sh.get("mime") or ""
                    ext = ".pdf" if "pdf" in mime else ".png" if "png" in mime else ".jpg"
                    p = os.path.join(SHEET_DIR, key + ext)
                    with open(p, "wb") as f:
                        f.write(base64.b64decode(data[1]))
                    self.sheets.setdefault(name, []).append(p)
                step()
            self._js_fetch(sh["url"], got, blob=True)
        step()
