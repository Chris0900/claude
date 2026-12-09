"""리뷰 수집기 — 네이버 브랜드스토어 / 구글 쇼핑.

비로그인 새 브라우저로 상품 페이지를 열고, '리뷰 전체보기'를 누른 뒤
바닥까지 스크롤 → 잠깐 대기 → 반복. 더 이상 늘지 않으면 종료.
CAPTCHA·접근 제한 화면이 보이면 우회하지 않고 즉시 멈춤.

사용: python collect.py urls.txt
출력: output/reviews_YYYYMMDD_HHMM.json / .csv  (review-analysis 입력 형식)
"""
import csv, json, random, re, sys, time
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

WAIT_MIN, WAIT_MAX = 2.0, 4.5      # 바닥 닿은 뒤 대기(초)
STALL_LIMIT = 4                     # 연속 n회 안 늘면 종료
PRODUCT_PAUSE = (8, 15)             # 상품 간 휴식(초)
BLOCK_WORDS = ["captcha", "unusual traffic", "자동입력", "비정상적인", "보안 확인", "접근이 제한"]
OUT = Path(__file__).parent / "output"


def blocked(page):
    try:
        body = page.inner_text("body", timeout=3000).lower()
    except Exception:
        return False
    return any(w in body for w in BLOCK_WORDS)


def pause(a=WAIT_MIN, b=WAIT_MAX):
    time.sleep(random.uniform(a, b))


def click_text(page, patterns):
    for pat in patterns:
        loc = page.get_by_text(re.compile(pat)).first
        try:
            if loc.count() and loc.is_visible():
                loc.scroll_into_view_if_needed(timeout=3000)
                pause(0.8, 1.5)
                loc.click(timeout=5000)
                return True
        except Exception:
            continue
    return False


def scroll_bottom(page):
    # 창 + 리뷰 레이어 등 스크롤 가능한 모든 영역을 바닥으로
    page.evaluate("""() => {
      window.scrollTo(0, document.body.scrollHeight);
      for (const el of document.querySelectorAll('*')) {
        const s = getComputedStyle(el);
        if (/(auto|scroll)/.test(s.overflowY) && el.scrollHeight > el.clientHeight + 50)
          el.scrollTop = el.scrollHeight;
      }
    }""")


# ---------------- 네이버 ----------------
def _walk_reviews(obj, acc):
    """응답 JSON 어디에 있든 reviewContent 가진 객체를 수집."""
    if isinstance(obj, dict):
        if "reviewContent" in obj:
            acc.append(obj)
        for v in obj.values():
            _walk_reviews(v, acc)
    elif isinstance(obj, list):
        for v in obj:
            _walk_reviews(v, acc)


def naver_row(r, url):
    return {
        "source_name": "naver_brandstore",
        "source_review_id": str(r.get("id", "")),
        "product_name": r.get("productName", ""),
        "option": r.get("productOptionContent", ""),
        "author": r.get("writerMemberMaskedId") or r.get("writerMemberId", ""),
        "review_date": (r.get("createDate") or "")[:10],
        "rating": r.get("reviewScore"),
        "text": (r.get("reviewContent") or "").strip(),
        "source_url": url,
    }


def collect_naver(page, url):
    got = {}

    def on_resp(resp):
        if "review" not in resp.url.lower():
            return
        if "json" not in (resp.headers.get("content-type") or ""):
            return
        try:
            acc = []
            _walk_reviews(resp.json(), acc)
            for r in acc:
                got[str(r.get("id") or hash(r.get("reviewContent")))] = r
        except Exception:
            pass

    page.on("response", on_resp)
    page.goto(url.split("#")[0], wait_until="domcontentloaded")
    pause(3, 5)
    if blocked(page):
        raise RuntimeError("접근 제한/CAPTCHA 감지")
    title = page.title()
    # 리뷰 탭 → 전체보기
    click_text(page, [r"^리뷰\s*\d", r"^리뷰$"])
    pause()
    click_text(page, [r"리뷰\s*전체\s*보기", r"리뷰\s*더\s*보기"])
    pause()

    stall, last = 0, -1
    while stall < STALL_LIMIT:
        scroll_bottom(page)
        pause()
        if blocked(page):
            print("  ! 접근 제한 감지 — 여기서 중단", flush=True)
            break
        # 페이지 번호형이면 '다음' 클릭 시도
        if len(got) == last:
            if not click_text(page, [r"^다음$", r"^더\s*보기$"]):
                stall += 1
            pause()
        else:
            stall = 0
        last = len(got)
        print(f"  리뷰 {len(got)}건", end="\r", flush=True)
    page.remove_listener("response", on_resp)
    rows = [naver_row(r, url) for r in got.values()]
    return title, rows


# ---------------- 구글 쇼핑 ----------------
GOOGLE_JS = """() => {
  // 별점(aria-label에 '별' 또는 'star')을 가진 블록을 리뷰 카드로 간주
  const out = [];
  const stars = document.querySelectorAll('[aria-label*="별"], [aria-label*="star" i]');
  for (const s of stars) {
    let card = s;
    for (let i = 0; i < 6 && card.parentElement; i++) {
      card = card.parentElement;
      if (card.innerText && card.innerText.length > 40) break;
    }
    const m = (s.getAttribute('aria-label') || '').match(/([0-9.]+)/);
    out.push({rating: m ? parseFloat(m[1]) : null, text: card.innerText.trim()});
  }
  return out;
}"""


def collect_google(page, url):
    page.goto(url, wait_until="domcontentloaded")
    pause(3, 5)
    if blocked(page):
        raise RuntimeError("접근 제한/CAPTCHA 감지")
    title = page.title()
    click_text(page, [r"리뷰\s*모두\s*보기", r"모든\s*리뷰", r"리뷰\s*전체\s*보기", r"See all reviews"])
    pause()
    seen = {}
    stall = 0
    while stall < STALL_LIMIT:
        scroll_bottom(page)
        pause()
        if blocked(page):
            print("  ! 접근 제한 감지 — 여기서 중단", flush=True)
            break
        before = len(seen)
        for r in page.evaluate(GOOGLE_JS):
            seen.setdefault(r["text"], r)
        if len(seen) == before:
            if not click_text(page, [r"리뷰\s*더\s*보기", r"^더보기$", r"More reviews"]):
                stall += 1
        else:
            stall = 0
        print(f"  리뷰 {len(seen)}건", end="\r", flush=True)
    rows = [{
        "source_name": "google_shopping", "source_review_id": "", "product_name": title,
        "option": "", "author": "", "review_date": "", "rating": r["rating"],
        "text": r["text"], "source_url": url,
    } for r in seen.values()]
    return title, rows


# ---------------- 실행 ----------------
def main(list_file):
    urls = [l.strip() for l in Path(list_file).read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")]
    OUT.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    collected_at = datetime.now().isoformat(timespec="seconds")
    products = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)   # 화면 보이게 실행
        ctx = browser.new_context(locale="ko-KR")      # 새 프로필 = 비로그인
        page = ctx.new_page()
        for i, url in enumerate(urls, 1):
            kind = "google" if "google." in url else "naver"
            print(f"[{i}/{len(urls)}] {kind} {url[:80]}")
            try:
                title, rows = (collect_google if kind == "google" else collect_naver)(page, url)
            except Exception as e:
                print(f"  실패: {e}")
                if "CAPTCHA" in str(e):
                    print("  접근 제한으로 전체 중단. 시간 두고 다시 실행할 것.")
                    break
                continue
            pid = (re.search(r"products/(\d+)", url) or re.search(r"product/(\d+)", url))
            for r in rows:
                r["collected_at"] = collected_at
            products.append({"id": pid.group(1) if pid else str(i), "name": title, "url": url, "rows": rows})
            print(f"\n  완료: {len(rows)}건")
            if i < len(urls):
                pause(*PRODUCT_PAUSE)
        browser.close()

    jpath = OUT / f"reviews_{stamp}.json"
    jpath.write_text(json.dumps(products, ensure_ascii=False, indent=1), encoding="utf-8")
    cpath = OUT / f"reviews_{stamp}.csv"
    with cpath.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["상품번호", "상품명", "출처", "원본리뷰ID", "옵션", "작성자", "작성일", "별점", "리뷰 원문", "출처 URL", "수집일"])
        for pr in products:
            for r in pr["rows"]:
                w.writerow([pr["id"], r["product_name"] or pr["name"], r["source_name"], r["source_review_id"],
                            r["option"], r["author"], r["review_date"], r["rating"], r["text"],
                            r["source_url"], r["collected_at"]])
    total = sum(len(pr["rows"]) for pr in products)
    print(f"\n저장: {jpath.name}, {cpath.name} (상품 {len(products)}개, 리뷰 {total}건)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "urls.txt")
