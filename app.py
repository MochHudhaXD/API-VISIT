from flask import Flask, jsonify
import aiohttp
import asyncio
import json
import random
from collections import Counter
from byte import Encrypt_ID
from Crypto.Cipher import AES
from Crypto.Util.Padding import pad
from visit_count_pb2 import Info

app = Flask(__name__)

# key AES OB56, sama dengan yang dipakai API info & like
AES_KEY = b'4>!?DMF*4U+:T$.4'
AES_IV = b'tru1*eN!tIC.b}j~'

def encrypt_api(plain_hex):
    cipher = AES.new(AES_KEY, AES.MODE_CBC, AES_IV)
    return cipher.encrypt(pad(bytes.fromhex(plain_hex), AES.block_size)).hex()

STATUS = Counter()  # hasil request terakhir, ditampilkan kalau gagal

ALL_REGIONS = ["BD", "ID", "IND", "BR", "US", "SAC", "NA"]
TARGET_SUCCESS = 1000

def load_tokens(server_name):
    try:
        if server_name == "IND":
            path = "token_ind.json"
        elif server_name in {"BR", "US", "SAC", "NA"}:
            path = "token_br.json"
        elif server_name == "ID":
            path = "token_id.json"
        else:
            path = "token_bd.json"

        with open(path, "r") as f:
            data = json.load(f)

        return [item["token"] for item in data if "token" in item and item["token"] not in ["", "N/A"]]
    except Exception as e:
        print(f"Token load error ({server_name}): {e}")
        return []

def get_url(server_name):
    if server_name == "IND":
        return "https://client.ind.freefiremobile.com/GetPlayerPersonalShow"
    elif server_name in {"BR", "US", "SAC", "NA"}:
        return "https://client.us.freefiremobile.com/GetPlayerPersonalShow"
    elif server_name == "ID":
        return "https://clientbp.ppmainecoonghj.com/GetPlayerPersonalShow"
    else:
        return "https://clientbp.ggblueshark.com/GetPlayerPersonalShow"

def parse_protobuf_response(response_data):
    try:
        info = Info()
        info.ParseFromString(response_data)
        return {
            "uid": info.AccountInfo.UID,
            "nickname": info.AccountInfo.PlayerNickname,
            "likes": info.AccountInfo.Likes,
            "region": info.AccountInfo.PlayerRegion,
            "level": info.AccountInfo.Levels
        }
    except:
        return None

def build_headers(token, url):
    return {
        "ReleaseVersion": "OB56",
        "X-GA": "v1 1",
        "Authorization": f"Bearer {token}",
        "Host": url.replace("https://", "").split("/")[0],
        "Content-Type": "application/x-www-form-urlencoded",
        "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 9; ASUS_Z01QD Build/PI)"
    }

async def visit(session, url, token, uid, data):
    try:
        async with session.post(url, headers=build_headers(token, url), data=data, ssl=False, timeout=5) as resp:
            STATUS[str(resp.status)] += 1
            if resp.status == 200:
                return True, await resp.read()
            return False, None
    except Exception as e:
        STATUS[type(e).__name__] += 1
        return False, None

async def send_until_target(tokens, uid, server_name, target_success=TARGET_SUCCESS):
    url = get_url(server_name)
    connector = aiohttp.TCPConnector(limit=100)
    total_success = 0
    total_sent = 0
    player_info = None
    token_count = len(tokens)

    async with aiohttp.ClientSession(connector=connector) as session:
        encrypted = encrypt_api("08" + Encrypt_ID(str(uid)) + "1801")
        data = bytes.fromhex(encrypted)

        while total_success < target_success:
            remaining = target_success - total_success
            batch_size = min(remaining, token_count)

            tasks = [
                visit(session, url, tokens[(total_sent + i) % token_count], uid, data)
                for i in range(batch_size)
            ]
            results = await asyncio.gather(*tasks)

            batch_success = 0
            for success, response in results:
                if success:
                    batch_success += 1
                    if player_info is None and response:
                        player_info = parse_protobuf_response(response)

            total_sent += batch_size
            total_success += batch_success

            print(f"Batch: {batch_size} | Success: {batch_success} | Total: {total_success}/{target_success}")

            if batch_success == 0:
                print("No progress in batch, aborting")
                break

    return total_success, total_sent, player_info

async def detect_region_async(uid):
    encrypted = encrypt_api("08" + Encrypt_ID(str(uid)) + "1801")
    data = bytes.fromhex(encrypted)
    connector = aiohttp.TCPConnector(limit=10)

    async with aiohttp.ClientSession(connector=connector) as session:
        for region in ALL_REGIONS:
            tokens = load_tokens(region)
            if not tokens:
                print(f"[Detect] Skipping {region}: no tokens")
                continue
            url = get_url(region)
            # coba sampai 5 token acak: satu token mati jangan sampai region dianggap tidak ketemu
            for token in random.sample(tokens, min(5, len(tokens))):
                try:
                    async with session.post(url, headers=build_headers(token, url), data=data, ssl=False, timeout=5) as resp:
                        print(f"[Detect] {region} -> {resp.status}")
                        if resp.status == 200:
                            info = Info()
                            info.ParseFromString(await resp.read())
                            if info.AccountInfo.UID > 0:
                                print(f"[Detect] Match: {region}")
                                return region
                            break
                except Exception as e:
                    print(f"[Detect] {region} error: {e}")
    return None

def process_visits(uid, region):
    tokens = load_tokens(region)
    if not tokens:
        return jsonify({"error": f"No valid tokens found for region {region}"}), 500

    print(f"Sending visits to UID: {uid} | Server: {region} | Tokens: {len(tokens)}")
    STATUS.clear()
    total_success, total_sent, player_info = asyncio.run(
        send_until_target(tokens, uid, region, target_success=TARGET_SUCCESS)
    )
    print(f"\nDONE! Total success: {total_success} | Total sent: {total_sent}")

    if player_info:
        return jsonify({
            "fail": TARGET_SUCCESS - total_success,
            "level": player_info.get("level", 0),
            "likes": player_info.get("likes", 0),
            "nickname": player_info.get("nickname", ""),
            "region": player_info.get("region", ""),
            "success": total_success,
            "uid": player_info.get("uid", 0)
        }), 200
    else:
        return jsonify({"error": "Could not decode player information",
                        "tokens": len(tokens), "success": total_success,
                        "status": dict(STATUS)}), 500

@app.route('/<int:uid>', methods=['GET'])
def send_visits_auto(uid):
    print(f"\nAuto-detecting region for UID: {uid}")
    region = asyncio.run(detect_region_async(uid))

    if not region:
        return jsonify({
            "error": "Could not detect region for this UID",
            "hint": "Coba manual: /ID/1569, /IND/1569, /BD/1569"
        }), 400

    print(f"Region detected: {region}")
    return process_visits(uid, region)

@app.route('/<string:server>/<int:uid>', methods=['GET'])
def send_visits_manual(server, uid):
    region = server.upper()
    valid = {"BD", "ID", "IND", "BR", "US", "SAC", "NA"}
    if region not in valid:
        return jsonify({"error": f"Invalid region. Use one of: {list(valid)}"}), 400
    return process_visits(uid, region)

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5600, debug=True)
