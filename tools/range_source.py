"""Feed an approved HTTPS snapshot to pmtiles with a cumulative range budget."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
from threading import BoundedSemaphore, Lock, Thread
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from inspect_region import require

TRANSFER_LIMIT = 2 * 1024**3


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, newurl):
        return None


class RangeServer(ThreadingHTTPServer):
    def __init__(self, address, handler):
        self.slots = BoundedSemaphore(4)
        super().__init__(address, handler)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


@contextmanager
def range_source(url, etag, budget):
    opener = build_opener(NoRedirect())
    headers = {"Accept-Encoding": "identity", "User-Agent": "CipuyDev-Maps regional builder"}
    with opener.open(Request(url, headers=headers, method="HEAD"), timeout=20) as response:
        size = int(response.headers.get("Content-Length", "0"))
        require(response.status == 200 and size >= 16384 and response.headers.get("ETag") == etag,
                "Snapshot HEAD must expose the pinned ETag and archive length")
    lock = Lock()
    stats = {"contentLength": size, "etag": etag, "reservedRangeBytes": 0, "requests": 0}

    def open_range(start, end, retry=True):
        length = end - start + 1
        with lock:
            require(stats["reservedRangeBytes"] + length <= budget, "Upstream transfer budget exhausted")
            stats["reservedRangeBytes"] += length
            stats["requests"] += 1
        request = Request(url, headers={**headers, "Range": f"bytes={start}-{end}", "If-Match": etag})
        try:
            response = opener.open(request, timeout=30)
        except HTTPError as error:
            error.close()
            if retry and error.code in (502, 504):
                return open_range(start, end, retry=False)
            raise
        if (response.status != 206 or response.headers.get("ETag") != etag or
                response.headers.get("Content-Range") != f"bytes {start}-{end}/{size}" or
                response.headers.get("Content-Length") != str(length) or
                response.headers.get("Content-Encoding", "identity") != "identity"):
            response.close()
            raise ValueError("Upstream ignored Range or changed snapshot")
        return response

    with open_range(0, 16383) as probe:
        data = probe.read(16384)
        require(len(data) == 16384 and data[:8] == b"PMTiles\x03", "Invalid PMTiles v3 range probe")

    class Handler(BaseHTTPRequestHandler):
        timeout = 30

        def log_message(self, *_):
            pass

        def do_GET(self):
            match = re.fullmatch(r"bytes=([0-9]{1,20})-([0-9]{1,20})", self.headers.get("Range", ""))
            if self.path != "/source.pmtiles" or not match:
                self.send_error(416)
                return
            start, end = map(int, match.groups())
            if not 0 <= start <= end < size or end - start + 1 == size:
                self.send_error(416)
                return
            try:
                upstream = open_range(start, end)
            except (OSError, ValueError) as error:
                self.send_error(502, explain=str(error))
                return
            with upstream:
                length = end - start + 1
                self.send_response(206)
                self.send_header("Content-Length", str(length))
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
                self.send_header("ETag", etag)
                self.end_headers()
                try:
                    while length:
                        chunk = upstream.read(min(length, 65536))
                        if not chunk:
                            return
                        self.wfile.write(chunk)
                        length -= len(chunk)
                except OSError:
                    return

    with RangeServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/source.pmtiles", stats
        finally:
            server.shutdown()
            worker.join()
