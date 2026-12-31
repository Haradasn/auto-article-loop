#!/usr/bin/env python3
"""票の記録（outside.csv と inside.csv）を数えて、表にする。
使い方: python3 votes/count_votes.py
"""
import csv
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
WIN = ("仕組みの記事", "直した後")


def show(name, title):
    groups = OrderedDict()
    with open(HERE / name, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            key = (r["比べた所"], r["仕組みの段"], r["テーマ"], r["相手"])
            groups.setdefault(key, []).append(r)
    print(f"## {title}\n")
    print("| 比べた所 | いつの仕組みか | テーマ | 相手 | 絞りやすい | 読みたい | 「読みたい」が「わずか」 |")
    print("|---|---|---|---|---|---|---|")
    for key, rows in groups.items():
        n = len(rows)
        easy = sum(r["絞りやすい"] in WIN for r in rows)
        read = sum(r["読みたい"] in WIN for r in rows)
        slight = sum(r["読みたいの差"] == "わずか" for r in rows)
        print("| " + " | ".join([*key, f"{easy}対{n - easy}", f"{read}対{n - read}", f"{n}人中{slight}人"]) + " |")
    print()


show("outside.csv", "仕組みの外の比べ")
show("inside.csv", "仕組みの中の比べと、読者の説明だけを替えた試し")
