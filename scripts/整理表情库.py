# -*- coding: utf-8 -*-
"""表情包整理：给每个表情用视觉模型打「人设分」，不合格的隔离掉。

用法：
    python scripts/整理表情库.py            # 整理全部
    python scripts/整理表情库.py --dry      # 只看打分，不动文件

人设：大肥鱼（可爱 AI 少女，卖萌/御姐两副面孔）
- 5 分：可爱、卖萌、乖巧、俏皮吐槽
- 3~4 分：中性可用
- 0~2 分：低俗、色情、血腥、政治、脏话、屎尿屁、恐怖、丑化、群友真人脸 —— 不收
"""
import argparse
import base64
import json
import os
import shutil
import sqlite3
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BRIDGE = os.path.join(HERE, "..", "bridge", "wechat_bridge.py")

提示 = (
    "这是要用在微信聊天里的表情包。角色人设：一只叫「大肥鱼」的 AI 少女，"
    "平时卖萌撒娇、偶尔清冷御姐。请判断这张表情包适不适合她发给别人。\n"
    "打分规则（只输出 JSON，不要多余文字）：\n"
    '{"适合度": 0-5, "描述": "一句话画面描述", "关键词": "空格分隔的3-6个词", "原因": "为什么给这个分"}\n'
    "5=很合适（可爱、卖萌、乖巧、俏皮吐槽、撒娇）；\n"
    "4=挺合适；3=中性，能用；\n"
    "2=勉强（略糙、略俗，但不至于难看）；\n"
    "1=不合适；0=绝对不行。\n"
    "凡是低俗、色情擦边、血腥暴力、政治敏感、骂人脏话、屎尿屁、恐怖恶心、丑化他人、"
    "真人露脸（隐私）的，一律 0~2 分。"
)


def _load_bridge():
    import importlib.util

    spec = importlib.util.spec_from_file_location("wb", BRIDGE)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["wb"] = mod
    spec.loader.exec_module(mod)
    return mod


def _mime(data: bytes) -> str:
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:4] == b"\x89PNG":
        return "image/png"
    if data[:4] in (b"GIF8",):
        return "image/gif"
    if data[:4] == b"RIFF":
        return "image/webp"
    return ""


def 打开库(pack):
    db = os.path.join(pack, "index.db")
    con = sqlite3.connect(db)
    cols = [r[1] for r in con.execute("PRAGMA table_info(memes)")]
    for 列, 类型 in (("人设分", "INTEGER"), ("人设备注", "TEXT"), ("隔离", "INTEGER DEFAULT 0")):
        if 列 not in cols:
            con.execute("ALTER TABLE memes ADD COLUMN %s %s" % (列, 类型))
    con.commit()
    return con


def _视觉设置():
    """从配置文件读视觉模型（主 + 备）。"""
    home = os.environ.get("DSH_HOME") or os.path.join(os.path.expanduser("~"), ".dsh")
    with open(os.path.join(home, "wechat-bridge-config.json"), encoding="utf-8-sig") as f:
        c = json.load(f)
    return {
        "主": str(c.get("视觉密钥") or "").strip(),
        "模型": str(c.get("视觉模型") or "").strip() or "Qwen/Qwen3-VL-8B-Instruct",
        "地址": str(c.get("视觉地址") or "").strip() or "https://api.siliconflow.cn/v1",
        "备": str(c.get("视觉备用密钥") or "").strip(),
        "备用模型": str(c.get("视觉备用模型") or "").strip() or "glm-4v-flash",
        "备用地址": str(c.get("视觉备用地址") or "").strip() or "https://open.bigmodel.cn/api/paas/v4",
    }


def _请求视觉(地址, key, 模型, data_url, 提示):
    import urllib.request

    体 = {
        "model": 模型,
        "max_tokens": 400,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": 提示},
            {"type": "image_url", "image_url": {"url": data_url}},
        ]}],
    }
    req = urllib.request.Request(
        "%s/chat/completions" % 地址.rstrip("/"),
        data=json.dumps(体, ensure_ascii=False).encode(),
        method="POST",
        headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=90) as r:
        出 = json.loads(r.read().decode("utf-8") or "{}")
    return ((出.get("choices") or [{}])[0].get("message", {}) or {}).get("content", "") or ""


def 打分(路径):
    数据 = open(路径, "rb").read()
    mime = _mime(数据)
    if not mime:
        return None
    设置 = _视觉设置()
    if not 设置["主"] and not 设置["备"]:
        raise SystemExit("没配视觉模型，先在设置里填「视觉密钥」")
    data_url = "data:%s;base64,%s" % (mime, base64.b64encode(数据).decode("ascii"))
    for key, 模型, 地址 in ((设置["主"], 设置["模型"], 设置["地址"]),
                            (设置["备"], 设置["备用模型"], 设置["备用地址"])):
        if not key:
            continue
        try:
            出 = (_请求视觉(地址, key, 模型, data_url, 提示) or "").strip()
        except Exception as e:
            print("   请求失败:", repr(e)[:90])
            continue
        if 出.startswith("```"):
            出 = 出.strip("`")
            if 出.startswith("json"):
                出 = 出[4:]
        try:
            i, j = 出.find("{"), 出.rfind("}")
            对 = json.loads(出[i:j + 1])
            return int(对.get("适合度", 3)), str(对.get("描述") or ""), str(对.get("关键词") or ""), str(对.get("原因") or "")
        except Exception:
            return 3, 出[:120], "", ""
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry", action="store_true", help="只看打分，不移动文件")
    ap.add_argument("--阈值", type=int, default=3, help="低于这个分就隔离（默认 3）")
    args = ap.parse_args()

    根 = os.path.join(os.path.expanduser("~"), ".dsh", "wechat-stickers")
    if not os.path.isdir(根):
        raise SystemExit("没有表情库目录：%s" % 根)
    留 = 收 = 0
    for pack in sorted(os.listdir(根)):
        目录 = os.path.join(根, pack)
        if not os.path.isdir(目录) or not os.path.exists(os.path.join(目录, "index.db")):
            continue
        print("== 库：%s" % pack)
        con = 打开库(目录)
        行们 = list(con.execute("select rowid, path, caption, 人设分, 隔离 from memes"))
        for rowid, path, cap, 分, 隔离 in 行们:
            路径 = os.path.join(目录, str(path).replace("/", os.sep))
            if not os.path.exists(路径):
                continue
            if 分 is not None and 隔离 == 0:
                print("  跳过（已打分）：%s → %s" % (os.path.basename(路径), 分))
                留 += 1
                continue
            结果 = 打分(路径)
            if not 结果:
                print("  打不了分（格式不支持）：%s" % os.path.basename(路径))
                continue
            分, 描述, 关键词, 原因 = 结果
            好 = 分 >= args.阈值
            print("  %s %s 分｜%s｜%s" % ("✅" if 好 else "❌", 分, 描述[:40], 原因[:30]))
            con.execute(
                "update memes set 人设分=?, 人设备注=?, 隔离=?, caption=case when ?=1 then ? else caption end, "
                "keywords=case when ?=1 and ?<>'' then ? else keywords end where rowid=?",
                (分, 原因, 0 if 好 else 1, 1 if 好 and 描述 else 0, 描述,
                 1 if 好 and 关键词 else 0, 关键词, 关键词, rowid))
            con.commit()
            if 好:
                留 += 1
            else:
                收 += 1
                if not args.dry:
                    坏 = os.path.join(目录, "rejected")
                    os.makedirs(坏, exist_ok=True)
                    try:
                        shutil.move(路径, os.path.join(坏, os.path.basename(路径)))
                        con.execute("update memes set 隔离=1 where rowid=?", (rowid,))
                        con.commit()
                        print("     → 已隔离")
                    except Exception as e:
                        print("     移动失败:", repr(e)[:60])
    print("\n完成：保留 %d，隔离 %d%s" % (留, 收, "（dry run，没动文件）" if args.dry else ""))


if __name__ == "__main__":
    main()
