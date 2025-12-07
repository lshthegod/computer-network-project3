import socket
import sys
import re

# 전역 이미지 필터 플래그
image_filter_on = False

def recv_until_double_crlf(sock):
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data

def recv_all(sock):
    data = b""
    while True:
        chunk = sock.recv(4096)
        if not chunk:
            break
        data += chunk
    return data

def parse_headers(header_bytes):
    text = header_bytes.decode("iso-8859-1", errors="replace")
    lines = text.split("\r\n")
    first_line = lines[0]
    headers = {}
    for line in lines[1:]:
        if not line or ":" not in line:
            continue
        k, v = line.split(":", 1)
        headers[k.strip().lower()] = v.strip()
    return first_line, headers

def build_headers(first_line, headers):
    lines = [first_line]
    for k, v in headers.items():
        lines.append(f"{k}: {v}")
    text = "\r\n".join(lines) + "\r\n\r\n"
    return text.encode("iso-8859-1")

def filter_img_tags(html_bytes, content_type):
    charset = "utf-8"
    lt = content_type.lower()
    if "charset=" in lt:
        for part in content_type.split(";"):
            part = part.strip()
            if part.lower().startswith("charset="):
                charset = part.split("=", 1)[1].strip()
                break

    try:
        html = html_bytes.decode(charset, errors="replace")
    except LookupError:
        html = html_bytes.decode("utf-8", errors="replace")

    # <img ...> → <ximg ...>
    html = re.sub(r"(?i)<\s*img", "<ximg", html)

    return html.encode(charset)

def decode_chunked(body):
    pos = 0
    out = b""
    length = len(body)

    while True:
        # 1) chunk size 라인 읽기
        line_end = body.find(b"\r\n", pos)
        if line_end == -1:
            break
        line = body[pos:line_end]
        pos = line_end + 2

        # 크기(16진수) 부분만 추출
        size_str = line.split(b";", 1)[0].strip()
        if not size_str:
            break

        try:
            size = int(size_str, 16)
        except ValueError:
            break

        # 0이면 끝
        if size == 0:
            break

        if pos + size > length:
            out += body[pos:]
            break

        out += body[pos:pos + size]
        pos += size

        # chunk data 뒤 \r\n 건너뛰기
        if body[pos:pos + 2] == b"\r\n":
            pos += 2

        return out

def handle_client(client_sock, client_addr, req_no):
    global image_filter_on
    server_sock = None

    try:
        # ----- 1. 클라이언트 요청 읽기 -----
        raw_req = recv_until_double_crlf(client_sock)
        if not raw_req:
            return

        h_end = raw_req.find(b"\r\n\r\n")
        if h_end == -1:
            return

        header_bytes = raw_req[:h_end + 4]
        body_rest = raw_req[h_end + 4:]

        request_line, req_headers = parse_headers(header_bytes)

        ua_value = req_headers.get("user-agent", "")
        ua_line = f"User-Agent: {ua_value}" if ua_value else ""

        try:
            method, uri, version = request_line.split()
        except ValueError:
            return

        # HTTPS CONNECT 는 무시
        if method.upper() == "CONNECT":
            return

        redirected = False

        # ----- 2. image_on / image_off 플래그 처리 -----
        if "image_off" in uri:
            image_filter_on = True
            uri = uri.replace("?image_off", "").replace("&image_off", "")
        elif "image_on" in uri:
            image_filter_on = False
            uri = uri.replace("?image_on", "").replace("&image_on", "")

        # ----- 3. 목적지 host / port / path 계산 -----
        host_header = req_headers.get("host", "")

        dst_host = ""
        dst_port = 80
        path = ""

        # absolute-form
        if uri.startswith("http://"):
            without = uri[len("http://"):]
            host_part, _, rest = without.partition("/")
            if ":" in host_part:
                dst_host, p = host_part.split(":", 1)
                try:
                    dst_port = int(p)
                except ValueError:
                    dst_port = 80
            else:
                dst_host = host_part
            path = "/" + rest if rest else "/"
        # origin-form
        else:
            if ":" in host_header:
                dst_host, p = host_header.split(":", 1)
                try:
                    dst_port = int(p)
                except ValueError:
                    dst_port = 80
            else:
                dst_host = host_header
            path = uri

        # ----- 4. Google 리다이렉트 (mnet.yonsei.ac.kr) -----
        if "google" in (dst_host or "").lower() or "google" in uri.lower():
            redirected = True
            dst_host = "mnet.yonsei.ac.kr"
            dst_port = 80
            path = "/"
            req_headers["host"] = dst_host

        # ----- 5. 요청 헤더 정리 -----
        hop_by_hop = [
            "connection", "proxy-connection", "keep-alive",
            "proxy-authenticate", "proxy-authorization",
            "te", "trailer", "transfer-encoding", "upgrade",
        ]
        to_del = [k for k in req_headers.keys() if k in hop_by_hop]
        for k in to_del:
            del req_headers[k]

        # 서버가 gzip을 보내지 않도록 헤더 제거
        if "accept-encoding" in req_headers:
            del req_headers["accept-encoding"]

        req_headers["connection"] = "close"
        if not host_header:
            req_headers["host"] = dst_host

        out_req_line = f"{method} {path} HTTP/1.0"
        out_req_headers = build_headers(out_req_line, req_headers)
        out_req = out_req_headers + body_rest

        # ----- 6. 로그 -----
        print(f"{req_no} [{'O' if redirected else 'X'}] Redirected "
              f"[{'O' if image_filter_on else 'X'}] Image filter")
        print(f"[CLI connected to {client_addr[0]}:{client_addr[1]}]")
        print("[CLI ==> PRX --- SRV]")
        print(f"> {request_line}")
        if ua_line:
            print(f"> {ua_line}")

        # 6.5 이미지 차단 로직
        if image_filter_on:
            is_image_request = False
            
            # (1) Accept 헤더 기반 판별
            accept_header = req_headers.get("accept", "").lower()
            if "image/" in accept_header and "text/html" not in accept_header:
                is_image_request = True

            # (2) URL 패턴 기반 판별
            if not is_image_request:
                clean_path = path.split('?')[0]
                # image 체크크
                pattern = r".*\.(png|jpg|jpeg|gif|bmp|svg|webp|ico)$|.*/(image|img)/.*"
                if re.match(pattern, clean_path, re.IGNORECASE):
                    is_image_request = True

            if is_image_request:
                # 404 응답 생성 및 전송
                not_found_resp = b"HTTP/1.0 404 Not Found\r\nConnection: close\r\n\r\n"
                client_sock.sendall(not_found_resp)

                # 로그 출력
                print("[CLI <== PRX]") 
                print("> 404 Not Found")
                print("[CLI disconnected]")
                print("[SRV disconnected]")
                
                client_sock.close()
                return

        # ----- 7. 서버 연결 및 요청 전송 -----
        server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server_sock.settimeout(10)
        server_sock.connect((dst_host, dst_port))
        print(f"[SRV connected to {dst_host}:{dst_port}]")

        server_sock.sendall(out_req)

        print("[CLI --- PRX ==> SRV]")
        print(f"> {out_req_line}")
        if ua_line:
            print(f"> {ua_line}")

        # ----- 8. 서버 응답 전체 읽기 -----
        raw_resp = recv_all(server_sock)
        if not raw_resp:
            return

        r_h_end = raw_resp.find(b"\r\n\r\n")
        if r_h_end == -1:
            client_sock.sendall(raw_resp)
            return

        resp_header_bytes = raw_resp[:r_h_end + 4]
        resp_body_bytes = raw_resp[r_h_end + 4:]

        status_line, resp_headers = parse_headers(resp_header_bytes)

        status_short = status_line
        try:
            parts = status_line.split(" ", 2)
            if len(parts) >= 3:
                status_short = f"{parts[1]} {parts[2]}"
        except Exception:
            pass

        content_type = resp_headers.get("content-type", "unknown")
        mime_for_log = content_type.split(";", 1)[0]

        print("[CLI --- PRX <== SRV]")
        print(f"> {status_short}")
        print(f"> {mime_for_log} {len(resp_body_bytes)}bytes ")

        # ----- 9. chunked 인코딩이면 평문으로 디코드 -----
        te_val = resp_headers.get("transfer-encoding", "")
        is_chunked = "chunked" in te_val.lower()

        if is_chunked:
            plain_body = decode_chunked(resp_body_bytes)
        else:
            plain_body = resp_body_bytes

        # ----- 10. HTML 내 태그 치환 (Passive Filter) -----
        send_body = plain_body
        send_headers = resp_headers.copy()

        # Content-Type이 unknown일 경우, 본문 앞부분으로 HTML 여부 추측
        is_html = "text/html" in content_type.lower()
        if not is_html and content_type == "unknown":
            head_snippet = plain_body[:200].lower()
            if b"<!doctype" in head_snippet or b"<html" in head_snippet:
                is_html = True

        # 태그 치환 수행
        if image_filter_on and is_html:
            send_body = filter_img_tags(plain_body, content_type)

        # 응답 헤더 재작성
        if "transfer-encoding" in send_headers:
            del send_headers["transfer-encoding"]
        if "content-encoding" in send_headers:
            del send_headers["content-encoding"]
        
        send_headers["content-length"] = str(len(send_body))
        send_headers["connection"] = "close"

        out_resp_header_bytes = build_headers(status_line, send_headers)
        out_resp = out_resp_header_bytes + send_body

        client_sock.sendall(out_resp)

        print("[CLI <== PRX --- SRV]")
        print(f"> {status_short}")
        print(f"> {mime_for_log} {len(send_body)}bytes ")
        print("[CLI disconnected]")
        print("[SRV disconnected]")

    except Exception as e:
        print(f"[ERROR] {e}")
    finally:
        try:
            client_sock.close()
        except Exception:
            pass
        if server_sock is not None:
            try:
                server_sock.close()
            except Exception:
                pass

def main():
    if len(sys.argv) != 2:
        print(f"Usage: python {sys.argv[0]} <PORT>")
        sys.exit(1)

    port = int(sys.argv[1])

    listen_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listen_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listen_sock.bind(("", port))
    listen_sock.listen(100)

    print(f"Starting proxy server on port {port}")

    req_no = 0
    try:
        while True:
            client_sock, client_addr = listen_sock.accept()
            req_no += 1
            handle_client(client_sock, client_addr, req_no)
    except KeyboardInterrupt:
        print("\nStopping proxy server...")
    finally:
        listen_sock.close()

if __name__ == "__main__":
    main()