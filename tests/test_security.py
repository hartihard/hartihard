"""Sicherheitstests für die Web-App (ohne Netzwerkzugriff)."""
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import app as webapp  # noqa: E402
import netguard  # noqa: E402


def _fake_dns(mapping):
    def resolver(host, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (mapping[host], 0))]
    return resolver


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(webapp, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(webapp, "DEFAULT_DOWNLOAD_DIR", tmp_path / "Videos")
    monkeypatch.setattr(netguard.socket, "getaddrinfo", _fake_dns({
        "www.youtube.com": "142.250.185.78",
        "intern.example": "192.168.1.1",
        "localhost": "127.0.0.1",
    }))
    webapp.jobs.clear()
    return webapp.app.test_client()


def test_bindet_nur_lokal():
    assert webapp.HOST == "127.0.0.1"


def test_fremder_host_header_abgelehnt(client):
    assert client.get("/settings", headers={"Host": "evil.example"}).status_code == 400
    assert client.get("/settings", headers={"Host": "localhost:5000"}).status_code == 200


def test_kein_tls_bypass():
    import ssl
    assert ssl._create_default_https_context is ssl.create_default_context
    root = Path(webapp.__file__).parent
    for name in ("app.py", "cli.py", "gui.py"):
        text = (root / name).read_text()
        assert "nocheckcertificate" not in text
        assert "_create_unverified_context" not in text


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8188/",
    "http://localhost/",
    "http://intern.example/video",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "file:///etc/passwd",
    "ftp://www.youtube.com/x",
    "https://user:pw@www.youtube.com/watch?v=x",
    "https://gibtsnicht.invalid/",
    "",
])
def test_interne_und_ungueltige_urls_abgelehnt(client, url):
    for endpoint in ("/info", "/download"):
        r = client.post(endpoint, json={"url": url})
        assert r.status_code == 400, (endpoint, url)
    assert webapp.jobs == {}


def test_oeffentliche_url_erlaubt():
    netguard.socket.getaddrinfo = _fake_dns({"www.youtube.com": "142.250.185.78"})
    try:
        assert netguard.validate_url(" https://www.youtube.com/watch?v=x ") == \
            "https://www.youtube.com/watch?v=x"
    finally:
        netguard.socket.getaddrinfo = socket.getaddrinfo


def test_generic_extractor_aus():
    import yt_dlp
    ydl = yt_dlp.YoutubeDL({**netguard.WEB_YDL_OPTS, "quiet": True})
    assert "Generic" not in ydl._ies


@pytest.mark.parametrize("path", ["/tmp/x", "/etc", "../../etc", "~/.config/autostart",
                                  "~/ComfyUI/custom_nodes/x"])
def test_settings_pfad_abgelehnt(client, tmp_path, path):
    r = client.post("/settings", json={"download_dir": path})
    assert r.status_code == 400
    assert not (tmp_path / "config.json").exists()


def test_settings_pfad_im_home_erlaubt(client, tmp_path):
    r = client.post("/settings", json={"download_dir": "~/ComfyUI/input"})
    assert r.status_code == 200
    assert r.json["config"]["download_dir"] == str(tmp_path / "ComfyUI" / "input")
    assert (tmp_path / "ComfyUI" / "input").is_dir()


def test_manipulierte_config_faellt_auf_standard_zurueck(client, tmp_path):
    (tmp_path / "config.json").write_text('{"download_dir": "/tmp/fremd"}')
    assert webapp.get_download_dir() == tmp_path / "Videos"


def test_job_limit(client, monkeypatch):
    monkeypatch.setattr(webapp.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda s: None})())
    for _ in range(webapp.MAX_ACTIVE_JOBS):
        assert client.post("/download", json={"url": "https://www.youtube.com/watch?v=x"}).status_code == 200
    assert client.post("/download", json={"url": "https://www.youtube.com/watch?v=x"}).status_code == 429


@pytest.mark.parametrize("url", ["http://[broken", "http://www.youtube.com:99999/", "http://[::1"])
def test_kaputte_url_gibt_400_statt_500(client, url):
    for endpoint in ("/info", "/download"):
        assert client.post(endpoint, json={"url": url}).status_code == 400, (endpoint, url)


def test_job_limit_bei_gleichzeitigen_anfragen(client, monkeypatch):
    import threading
    import time

    RealThread = threading.Thread
    monkeypatch.setattr(webapp.threading, "Thread", lambda *a, **k: type("T", (), {"start": lambda s: None})())
    real_detect = webapp.detect_platform

    def slow_detect(url):
        time.sleep(0.01)  # Zeitfenster zwischen Prüfung und Eintrag vergrößern
        return real_detect(url)

    monkeypatch.setattr(webapp, "detect_platform", slow_detect)
    codes = []
    barrier = threading.Barrier(8)

    def fire():
        c = webapp.app.test_client()
        barrier.wait()
        codes.append(c.post("/download", json={"url": "https://www.youtube.com/watch?v=x"}).status_code)

    workers = [RealThread(target=fire) for _ in range(8)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    assert codes.count(200) == webapp.MAX_ACTIVE_JOBS
    assert len([j for j in webapp.jobs.values() if j["status"] == "running"]) == webapp.MAX_ACTIVE_JOBS


def _start_job(job_id):
    webapp.jobs[job_id] = {"status": "running", "progress": 0, "filename": None}


def test_fehler_beim_ordner_gibt_slot_frei(client, monkeypatch):
    def boom():
        raise OSError("nicht beschreibbar")
    monkeypatch.setattr(webapp, "get_download_dir", boom)
    _start_job("j1")
    webapp._run_download("j1", "https://www.youtube.com/watch?v=x", "best")
    assert webapp.jobs["j1"]["status"] == "error"


def test_uebersprungener_download_ist_fehler(client, monkeypatch, tmp_path):
    class FakeYDL:
        def __init__(self, opts): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download): return {"title": "zu gross"}
    monkeypatch.setattr(webapp.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(webapp, "get_download_dir", lambda: tmp_path)
    _start_job("j2")
    webapp._run_download("j2", "https://www.youtube.com/watch?v=x", "best")
    assert webapp.jobs["j2"]["status"] == "error"
    assert webapp.jobs["j2"]["filename"] is None


def test_erfolgreicher_download_liefert_datei(client, monkeypatch, tmp_path):
    class FakeYDL:
        def __init__(self, opts): self.tmpl = opts["outtmpl"]
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def extract_info(self, url, download):
            Path(self.tmpl.replace("%(title).80s", "clip").replace("%(ext)s", "mp4")).write_bytes(b"x")
            return {"title": "clip"}
    monkeypatch.setattr(webapp.yt_dlp, "YoutubeDL", FakeYDL)
    monkeypatch.setattr(webapp, "get_download_dir", lambda: tmp_path)
    _start_job("j3")
    webapp._run_download("j3", "https://www.youtube.com/watch?v=x", "best")
    assert webapp.jobs["j3"]["status"] == "done"
    assert webapp.jobs["j3"]["filename"] == "j3_clip.mp4"


def test_cleanup_laufender_job_abgelehnt(client):
    _start_job("j4")
    assert client.delete("/cleanup/j4").status_code == 409
    assert "j4" in webapp.jobs
    webapp.jobs["j4"]["status"] = "error"
    assert client.delete("/cleanup/j4").status_code == 200
    assert "j4" not in webapp.jobs
