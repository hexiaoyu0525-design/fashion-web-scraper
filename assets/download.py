#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fashion-web-scraper 批量并发下载器

把「一张张点下载」变成「一次批量下载」：并发、重试、断点续传、URL 去重、自动 manifest。

用法：
  python download.py urls.txt --out <目录> --prefix LV_SS27_keylook --workers 16 --referer <来源页>

格式策略（--format，默认 original）：
  original  默认。先去参数取站点原图（分辨率最高）；失败自动回退到 CDN 改写(jpeg)，再失败才记失败
  jpeg      强制 jpeg，兼容 CLO3D / 生图垫图 / 排版软件；失败回退源格式
  png       强制 png
  keep      保持源格式，不改写不改参数
"""

import argparse
import csv
import io
import os
import re
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")

IMAGE_SIGS = (
    (b"\xff\xd8\xff", ".jpg"),
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
)

try:
    from PIL import Image  # Pillow 可选：把 webp/avif 转成 jpeg/png
    HAS_PIL = True
except Exception:
    HAS_PIL = False


def sniff_image(data):
    """按文件头判断真实格式，返回 (是否图片, 扩展名)。"""
    for sig, ext in IMAGE_SIGS:
        if data.startswith(sig):
            return True, ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return True, ".webp"
    if data[4:8] == b"ftyp" and data[8:12] in (b"avif", b"avis"):
        return True, ".avif"
    return False, ""


def strip_query(url):
    return url.split("#")[0].split("?")[0]


def rewrite_format(url, target):
    """把 CDN 的 format/webp 换成 format/<target>（七牛/通用写法）。"""
    return re.sub(r"(format/)(webp|jpeg|jpg|png|avif|gif)",
                  lambda m: m.group(1) + target, url, flags=re.IGNORECASE)


def prepare_urls(url, fmt):
    """返回按优先级排列的候选 URL 列表（回退链）。"""
    if fmt == "original":
        return [strip_query(url), rewrite_format(url, "jpeg"), url]
    if fmt == "jpeg":
        return [rewrite_format(url, "jpeg"), url]
    if fmt == "png":
        return [rewrite_format(url, "png"), url]
    return [url]


def convert_image(data, fmt):
    """用 Pillow 转格式，失败返回 (None, '')。"""
    if not HAS_PIL:
        return None, ""
    try:
        img = Image.open(io.BytesIO(data))
        if fmt == "jpeg":
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, "JPEG", quality=95, optimize=True)
            return buf.getvalue(), ".jpg"
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue(), ".png"
    except Exception:
        return None, ""


def safe_name(text: str, limit: int = 60) -> str:
    text = re.sub(r"[^\w\u4e00-\u9fff\-]+", "_", text, flags=re.UNICODE)
    return text.strip("_")[:limit] or "img"


class Downloader:
    def __init__(self, out_dir, prefix, workers, retries, timeout, min_bytes,
                 referer, fmt):
        self.out_dir = out_dir
        self.prefix = prefix
        self.workers = workers
        self.retries = retries
        self.timeout = timeout
        self.min_bytes = min_bytes
        self.referer = referer
        self.fmt = fmt
        self.lock = threading.Lock()
        self.rows = []
        self.ok = 0
        self.fail = 0
        self.skip = 0
        self.fallback = 0

    def fetch(self, url: str, referer: str):
        """下载单条 URL，返回 (bytes, sniffed_ext)。"""
        req = urllib.request.Request(url, headers={
            "User-Agent": UA,
            "Accept": "image/avif,image/webp,image/*,*/*;q=0.8",
        })
        if referer:
            req.add_header("Referer", referer)
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            data = resp.read()
        is_img, ext = sniff_image(data)
        if not is_img:
            raise ValueError("非图片内容（可能是错误页/拦截页）")
        if len(data) < self.min_bytes:
            raise ValueError("文件过小(%d B)，疑似占位图" % len(data))
        return data, ext

    def task(self, idx, url, name, source_page):
        if name:
            base = os.path.join(self.out_dir, safe_name(os.path.splitext(name)[0]))
        elif self.prefix:
            base = os.path.join(self.out_dir, "%s_%03d" % (self.prefix, idx))
        else:
            base = os.path.join(self.out_dir,
                                safe_name(os.path.basename(strip_query(url)) or "img"))

        # 断点续传：同主名任意图片扩展名已存在且体积达标则跳过
        for e in (".jpg", ".jpeg", ".png", ".webp", ".avif", ".gif"):
            cand = base + e
            if os.path.exists(cand) and os.path.getsize(cand) >= self.min_bytes:
                with self.lock:
                    self.skip += 1
                    self.rows.append([os.path.basename(cand), url, source_page,
                                      os.path.getsize(cand), "已存在跳过", ""])
                return

        candidates = prepare_urls(url, self.fmt)
        attempts = []
        for _ in range(self.retries):
            attempts.extend(candidates)
        referer = source_page or self.referer

        last_err = ""
        for i, prepared in enumerate(attempts):
            try:
                data, src_ext = self.fetch(prepared, referer)
                final_ext, note = src_ext, "OK"
                used_fallback = (i % len(candidates)) > 0

                if self.fmt in ("jpeg", "png"):
                    final_ext = ".jpg" if self.fmt == "jpeg" else ".png"
                    if src_ext != final_ext:
                        conv, _ = convert_image(data, self.fmt)
                        if conv:
                            data = conv
                            note = "OK(由%s转%s)" % (src_ext.lstrip("."), final_ext.lstrip("."))
                        else:
                            final_ext = src_ext
                            note = "OK(转换不可用，保留%s)" % src_ext.lstrip(".")

                if used_fallback:
                    note = note.replace("OK", "OK(回退)", 1)

                if final_ext == ".jpeg":  # 统一扩展名，符合 <品牌>_<季>_<内容>_<序号>.jpg 命名规范
                    final_ext = ".jpg"

                final_path = base + final_ext
                tmp = final_path + ".part"
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, final_path)
                with self.lock:
                    self.ok += 1
                    if used_fallback:
                        self.fallback += 1
                    self.rows.append([os.path.basename(final_path), url, source_page,
                                      len(data), note, prepared])
                    done = self.ok + self.fail + self.skip
                    if done % 10 == 0:
                        print("  进度 %d/%d" % (done, self.total), flush=True)
                return
            except Exception as e:
                last_err = str(e)
                # 只在整轮回退链跑完后再退避，同轮内直接换下一个候选，避免白等
                if (i + 1) % len(candidates) == 0:
                    round_no = (i + 1) // len(candidates)
                    time.sleep(min(1.0 * round_no, 4))

        with self.lock:
            self.fail += 1
            self.rows.append([os.path.basename(base) + "?", url, source_page, 0,
                              "失败:%s" % last_err[:120], ""])
        print("  失败 %s -> %s" % (url, last_err[:80]), flush=True)

    def run(self, tasks):
        self.total = len(tasks)
        t0 = time.time()
        with ThreadPoolExecutor(max_workers=self.workers) as pool:
            futures = [pool.submit(self.task, *t) for t in tasks]
            for f in as_completed(futures):
                f.result()
        elapsed = time.time() - t0
        mf = os.path.join(self.out_dir, "manifest.csv")
        with open(mf, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["文件名", "来源URL", "来源页", "字节", "状态", "实际请求URL"])
            w.writerows(self.rows)
        print("\n完成：成功 %d / 失败 %d / 跳过 %d，耗时 %.1fs"
              % (self.ok, self.fail, self.skip, elapsed))
        if self.fallback:
            print("其中回退取图 %d 张（原图不可用，已按回退链取到）" % self.fallback)
        if self.ok and elapsed > 0:
            print("平均 %.2f 张/秒" % (self.ok / elapsed))
        print("manifest: %s" % mf)


def main():
    ap = argparse.ArgumentParser(description="fashion-web-scraper 批量并发下载器")
    ap.add_argument("list_file", help="URL 清单（txt/tsv）")
    ap.add_argument("--out", required=True, help="落盘目录")
    ap.add_argument("--prefix", default="", help="文件名前缀，建议写全三段，如 LV_SS27_keylook")
    ap.add_argument("--workers", type=int, default=16, help="并发线程数（默认 16）")
    ap.add_argument("--retries", type=int, default=3, help="失败重试次数（默认 3）")
    ap.add_argument("--timeout", type=int, default=30, help="单次超时秒数")
    ap.add_argument("--min-bytes", type=int, default=3000,
                    help="最小文件字节（默认 3000，过滤 1x1 占位图）")
    ap.add_argument("--referer", default="", help="统一 Referer（多数图片 CDN 缺它会 403）")
    ap.add_argument("--format", default="original",
                    choices=["original", "jpeg", "png", "keep"],
                    help="original(默认，取原图+自动回退)/jpeg/png/keep")
    args = ap.parse_args()

    tasks = []
    with open(args.list_file, "r", encoding="utf-8-sig") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = [p.strip() for p in line.split("\t")]
            url = parts[0]
            name = parts[1] if len(parts) > 1 else ""
            src = parts[2] if len(parts) > 2 else ""
            tasks.append((len(tasks) + 1, url, name, src))

    seen, uniq = set(), []
    for t in tasks:
        if t[1] in seen:
            continue
        seen.add(t[1])
        uniq.append(t)
    if len(tasks) != len(uniq):
        print("URL 去重：%d -> %d" % (len(tasks), len(uniq)))
    if args.format in ("jpeg", "png") and not HAS_PIL:
        print("提示：未安装 Pillow，CDN 若仍返回 webp 将原样保留（pip install pillow 可自动转换）")

    os.makedirs(args.out, exist_ok=True)
    Downloader(args.out, args.prefix, args.workers, args.retries,
               args.timeout, args.min_bytes, args.referer, args.format).run(uniq)


if __name__ == "__main__":
    main()
