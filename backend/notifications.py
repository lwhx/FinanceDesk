"""Fixed-host, opt-in notifications. No credentials or response bodies in logs."""
import http.client
import json
import os
import re
from dataclasses import dataclass,field
from urllib.parse import urlencode

CHANNELS=("serverchan","telegram")


class NotificationError(Exception):
    def __init__(self,code,retryable=False):
        self.code,self.retryable=code,retryable
        super().__init__(code)


@dataclass(frozen=True)
class Destination:
    channel: str
    host: str
    path: str=field(repr=False)
    chat_id: str=field(default="",repr=False)


def destinations_from_values(enabled, serverchan_sendkey="", telegram_bot_token="", telegram_chat_id=""):
    """基于显式配置值构造通知通道目标，不读取环境变量。"""
    result={}
    states={channel:"disabled" for channel in CHANNELS}
    if not enabled:
        return result,states
    key=(serverchan_sendkey or "").strip()
    states["serverchan"]="not_configured"
    if key:
        turbo=re.fullmatch(r"SCT[A-Za-z0-9]{8,200}",key)
        app=re.fullmatch(r"sctp([0-9]{1,18})t[A-Za-z0-9]{8,200}",key)
        if turbo:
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
            raise NotificationError("provider_http_"+str(status),status==429 or status>=500)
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
        body=urlencode({"title":title,"desp":message}).encode()
        reply=post(destination.host,destination.path,body,"application/x-www-form-urlencoded")
        if type(reply.get("code")) is not int or reply["code"]!=0:
            raise NotificationError("provider_rejected")
    elif destination.channel=="telegram":
        body=json.dumps({"chat_id":destination.chat_id,"text":title+"\n\n"+message},
                        ensure_ascii=False).encode()
        reply=post(destination.host,destination.path,body,"application/json")
        if reply.get("ok") is not True:
            raise NotificationError("provider_rejected")
    else:
        raise NotificationError("unknown_channel")
