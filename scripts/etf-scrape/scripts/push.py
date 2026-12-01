# 通知
import time
import hmac
import hashlib
import base64
import os
import sys
import urllib.parse
import requests
import json

# push.py 在 scripts/ 子目录、conf.py 在上一级：补齐搜索路径，任意目录 import 都能找到
_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from conf import ding_key_list,etf_list,error_key

send_key = {}
ding_key = {}
ding_key_benben = {}
ding_key_test = {}
ding_key_debug = {}
ad = {}
# 设置超时时间


class TimeoutSession(requests.Session):
    def __init__(self, default_timeout=(3, 10)):
        super().__init__()
        self.default_timeout = default_timeout

    def request(self, *args, **kwargs):
        if "timeout" not in kwargs:
            kwargs["timeout"] = self.default_timeout
        return super().request(*args, **kwargs)


requests_session = TimeoutSession(default_timeout=(5, 12))

push_text_len = 120
global_headers = {'Content-Type': 'application/json'}
DING_URL = 'https://oapi.dingtalk.com/robot/send?access_token='

def push_error(type, text, link=None, desc=None):
    token = error_key
    url = 'https://api2.pushdeer.com/message/push'
    desp = ''
    if desc:
        desp = desp + "#### 帖子: " + desc + " \n "
    if link:
        desp = desp + f'#### [直达链接]({link})'
    data = {
        'pushkey': token,
        'text': type + ': ' + text,
        'desp': desp
    }
    requests_session.post(url, data)

# ---- 重大故障告警：同一天只发一次，避免轰炸 ----
_fatal_alert_day = None


def push_fatal_once(reason: str = "") -> bool:
    """服务重大故障时调用 push_error 通知，一天内只发第一条。

    触发方：常驻循环里连续重试失败 / 未捕获异常。普通单次失败不告警。
    返回是否真的发送了。
    """
    global _fatal_alert_day
    today = time.strftime("%Y%m%d")
    if _fatal_alert_day == today:
        return False
    _fatal_alert_day = today
    try:
        push_error('异常', '虾星球AI分析服务故障,请登录服务器查看日志', desc=reason or None)
        return True
    except Exception:  # noqa: BLE001 - 告警通道挂了也不能影响主流程
        return False

def get_dingding_sign(secret):
    # 获取当前时间戳（毫秒）
    timestamp = str(round(time.time() * 1000))
    # 计算签名
    secret_enc = secret.encode('utf-8')
    string_to_sign = f"{timestamp}\n{secret}"
    string_to_sign_enc = string_to_sign.encode('utf-8')
    hmac_code = hmac.new(secret_enc, string_to_sign_enc,
                         digestmod=hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))

    return f'&timestamp={timestamp}&sign={sign}'

def push_dingding_sign_by_up(UP1, msg_data, token_keys=[]):
    global ding_key_list
    global DING_URL
    global push_text_len
    global global_headers
    tokens = []
    ads = []
    UP = etf_list[0]
    if len(token_keys) < 1:
        token_keys = UP['keys']

    for item in token_keys:
        current = next(
            (item1 for item1 in ding_key_list if item1['mid'] == item), None)
        if current and UP['mid'] in current['ups']:
            tokens = tokens + current['ding_keys']
            ads.extend([current.get('ad', False)] * len(current['ding_keys']))

    for i, tokenTemp in enumerate(tokens):
        item = tokenTemp.split('&&')
        token = item[0]
        secret = item[1]
        url = DING_URL + token + get_dingding_sign(secret)

        title_temp = msg_data['label'] + ' ' + msg_data['title']

        title = f'{title_temp} {msg_data["content"]}'

        title = title[0:push_text_len]
        text = ''
        if bool(title_temp.strip()):
            text = f'##### **{ title_temp.strip() }**'
        if msg_data.get("content"):
            text = f'{text} \n\n {msg_data["content"]}'

        if msg_data.get('link'):
            text = f'{text} \n\n [直达链接]({msg_data["link"]})'
        if msg_data.get('img'):
            text = f'{text} \n\n ![图片]({msg_data["img"]})'
        if ad.get('ad_info'):
            if len(ads) > i and ads[i]:
                text = f'{text} \n\n {ad["ad_info"]}'

        data = {
            "msgtype": "markdown",
            "markdown": {
                "title": title,
                "text": text
            }
        }
        requests_session.post(url, json.dumps(data), headers=global_headers)