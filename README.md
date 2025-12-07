# HTTP Transparent Proxy Server

HTTP 1.0/1.1 기반의 투명 프록시 서버로, **도메인 기반 리다이렉션**, **이미지 필터링(Active & Passive)**, **Chunked 인코딩 처리**, **헤더 재작성**, **HTML 태그 치환** 기능을 포함한다.

---

## 프로젝트 개요

이 프로젝트는 Python 소켓 프로그래밍만을 활용하여 **HTTP 프록시 서버의 핵심 동작을 직접 구현**하는 것이 목표이다.
프록시는 **클라이언트 요청 → 헤더 파싱 → 정책 적용 → 목적지 서버와 통신 → 응답 가공 → 클라이언트 반환**이라는 전체 흐름을 단일 스레드 환경에서 처리한다.

---

## 주요 기능

### 1. URL 기반 리다이렉션

요청된 URL 또는 Host에 `"google"` 문자열이 포함되면
→ **mnet.yonsei.ac.kr** 로 목적지를 강제 변경한다.

---

### 2. 이미지 필터링 (Image ON/OFF)

전역 플래그 `image_filter_on` 으로 제어한다.

#### ✔ Active Filtering (요청 차단)

* 이미지 파일 요청(`.png`, `.jpg`, `.webp`, …) 또는
  `Accept: image/*` 요청이 들어오면
  → 서버로 전달하지 않고 **즉시 404 반환**

#### ✔ Passive Filtering (응답 수정)

* HTML 응답에서 `<img>` 태그를 `<ximg>` 로 치환
  → 브라우저가 이미지를 렌더링하지 못하게 함
  (레포트 4페이지 내용 반영)

즉, **요청 단계 + 응답 단계** 모두에서 이미지를 차단하는 이중 구조.

---

### 3. Chunked 인코딩 복원

HTTP/1.1 서버가 `Transfer-Encoding: chunked` 형태로 보낸 응답은
→ `decode_chunked()` 함수로 **완전한 바디로 재조립**
→ HTML 태그 치환 후 Content-Length 재계산

---

### 4. Hop-by-Hop 헤더 제거 및 연결 관리

* `Connection`, `Proxy-Connection`, `Keep-Alive`, `TE` 등 Hop-by-hop 헤더 제거
* `Connection: close` 강제 설정
* `Accept-Encoding` 제거 → gzip 등 압축 응답 방지

이유: 압축 응답은 HTML 태그 치환이 불가능하기 때문

---

## 전체 동작 흐름


1. **Client 요청 수신**
2. **헤더 파싱 및 옵션 처리**
3. **URL/Host에 “google” 포함 여부 검사**

   * 포함됨 → 목적지를 `mnet.yonsei.ac.kr` 로 재설정
4. **필터 ON & 이미지 요청 여부 확인**

   * 이미지 요청이면 **404 응답 후 종료**
5. **목적지 서버로 요청 전달**
6. **서버 응답 수신**
7. **필터 ON & HTML 응답 여부 검사**

   * HTML 문서라면 `<img>` → `<ximg>` 치환
8. **최종 응답을 클라이언트에게 전송**

---

## 실행 방법

```bash
python prx.py <PORT>
```

예시:

```bash
python prx.py 9001
```

브라우저에서 프록시 설정 후:

```
http://example.com?image_off   # 이미지 필터 ON
http://example.com?image_on    # 이미지 필터 OFF
```

---

## 코드 구조 요약

### 주요 함수

| 함수                         | 설명                     |
| -------------------------- | ---------------------- |
| `recv_until_double_crlf()` | HTTP 헤더 끝까지 수신         |
| `parse_headers()`          | 헤더를 dict 형태로 파싱        |
| `handle_client()`          | 전체 요청–응답 처리의 핵심 로직     |
| `decode_chunked()`         | Chunked 인코딩 복원         |
| `filter_img_tags()`        | HTML에서 `<img>` 태그 치환   |
| `build_headers()`          | 다시 작성된 헤더를 문자열/바이트로 조립 |


---

## 디자인 포인트

* **압축 응답 제거 & 평문 HTML 처리 강제**
* **능동적 차단(404) + 수동적 차단(태그 치환)의 이중 구조**
* **프록시 특성에 맞게 Hop-by-hop 헤더를 전부 제거**
* **Socket만 이용한 순수 Python HTTP Proxy 구현**
