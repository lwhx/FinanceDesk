"""Fixed-host, opt-in notifications. No credentials or response bodies in logs."""
import http.client
import json
import os
import re
from dataclasses import dataclass,field
from urllib.parse import urlencode

CHANNELS=("serverchan","telegram")
SERVERCHAN_TURBO_RE = re.compile(r"SCT[A-Za-z0-9]{8,200}")
SERVERCHAN_APP_RE = re.compile(r"sctp([0-9]{1,18})t[A-Za-z0-9]{8,200}")
SERVERCHAN_MAX_RE = re.compile(r"scx-([0-9]{1,18})-[A-Za-z0-9]{24}")


def alert_text(now, timezone, site, entries):
    body = "\n".join("· " + message for _, message in entries)
    return f"{now:%Y-%m-%d %H:%M} ({timezone}) 检测到异常\n\n{body}\n\n请登录 {site} 核查当前状态。"


class NotificationError(Exception):
    def __init__(self,code,retryable=False,retry_after=0):
        self.retry_after=retry_after
        self.code,self.retryable=code,retryable
        super().__init__(code)


@dataclass(frozen=True)
class Destination:
    channel: str
    host: str
    path: str=field(repr=False)
    chat_id: str=field(default="",repr=False)
    max_key: str=field(default="",repr=False)


def destinations_from_values(enabled, serverchan_sendkey="", telegram_bot_token="", telegram_chat_id=""):
    """基于显式配置值构造通知通道目标，不读取环境变量。"""
    result={}
    states={channel:"disabled" for channel in CHANNELS}
    if not enabled:
        return result,states
    key=(serverchan_sendkey or "").strip()
    states["serverchan"]="not_configured"
    if key:
        app=SERVERCHAN_APP_RE.fullmatch(key)
        modern=SERVERCHAN_MAX_RE.fullmatch(key)
        if modern:
            result["serverchan"]=Destination("serverchan",modern[1]+".max.ft07.com","/v1/send",max_key=key)
        elif SERVERCHAN_TURBO_RE.fullmatch(key):
            result["serverchan"]=Destination("serverchan","sctapi.ftqq.com","/"+key+".send")
        elif app:
            result["serverchan"]=Destination("serverchan",app[1]+".push.ft07.com","/send/"+key+".send")
        states["serverchan"]="configured" if "serverchan" in result else "invalid"
    token=(telegram_bot_token or "").strip()
    chat=(telegram_chat_id or "").strip()
    states["telegram"]="not_configured"
    if token or chat:
        if re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,150}",token) and re.fullmatch(r"-?[0-9]{1,20}",chat):
            result["telegram"]=Destination("telegram","api.telegram.org","/bot"+token+"/sendMessage",chat)
        states["telegram"]="configured" if "telegram" in result else "invalid"
    return result,states


def destinations(enabled):
    return destinations_from_values(
        enabled,
        os.environ.get("NOTIFY_SERVERCHAN_SENDKEY",""),
        os.environ.get("NOTIFY_TELEGRAM_BOT_TOKEN",""),
        os.environ.get("NOTIFY_TELEGRAM_CHAT_ID",""),
    )


def post_json(host,path,body,content_type):
    # HTTPSConnection verifies TLS by default, does not follow redirects or log URL paths.
    conn=http.client.HTTPSConnection(host,timeout=10)
    try:
        conn.request("POST",path,body=body,headers={"Content-Type":content_type,"Accept":"application/json",
                                                    "Accept-Encoding":"identity"})
        response=conn.getresponse()
        status=response.status
        if not 200<=status<300:
            wait = response.getheader("Retry-After") if status == 429 else None
            retry_after = int(wait) if wait and re.fullmatch(r"[0-9]{1,9}", wait) else 0
            raise NotificationError("provider_http_"+str(status), status==429 or status>=500, retry_after)
        raw=response.read(131073)
        if len(raw)>131072:
            raise NotificationError("provider_response_too_large")
        value=json.loads(raw)
        if not isinstance(value,dict):
            raise NotificationError("provider_invalid_response")
        return value
    except NotificationError:
        raise
    except (ValueError,UnicodeError):
        raise NotificationError("provider_invalid_response") from None
    except (OSError,http.client.HTTPException):
        # A lost response may follow acceptance. Retries are bounded, not exactly once.
        raise NotificationError("provider_transport_error",True) from None
    finally:
        conn.close()


def send_notification(destination,title,message,post=post_json):
    if destination.channel=="serverchan":
        if destination.max_key:
            # The native Max endpoint accepts the key in JSON and replies with a numeric push ID.
            body=json.dumps({"key":destination.max_key,"title":title,"desp":message},ensure_ascii=False).encode()
            reply=post(destination.host,destination.path,body,"application/json")
            push_id=reply.get("pushid") or reply.get("message_id")
            if reply.get("error") or ("code" in reply and (type(reply["code"]) is not int or reply["code"] != 0)):
                raise NotificationError("provider_rejected")
            if not re.fullmatch(r"[1-9][0-9]{0,30}",str(push_id)):
                raise NotificationError("provider_invalid_response")
            return
        body=urlencode({"title":title,"desp":message}).encode()
        reply=post(destination.host,destination.path,body,"application/x-www-form-urlencoded")
        code=reply.get("code")
        if type(code) is not int:
            raise NotificationError("provider_invalid_response")
        if code:
            # Only fixed categories and small integer codes reach the queue, never the raw message.
            message=reply.get("message")
            reason=message[:512].lower() if isinstance(message,str) else ""
            category=next((name for name,words in (
                ("quota", ("额度","配额","次数上限","quota")),
                ("rate", ("频率","过于频繁","rate limit")),
                ("key", ("sendkey","密钥","invalid key")),
                ("channel", ("通道","未绑定","未关注")),
            ) if any(word in reason for word in words)), "other")
            suffix=str(code) if abs(code)<10**9 else "unknown"
            raise NotificationError(f"provider_rejected_{category}_{suffix}")
    elif destination.channel=="telegram":
        body=json.dumps({"chat_id":destination.chat_id,"text":title+"\n\n"+message},
                        ensure_ascii=False).encode()
        reply=post(destination.host,destination.path,body,"application/json")
        if reply.get("ok") is not True:
            raise NotificationError("provider_rejected")
    else:
        raise NotificationError("unknown_channel")
