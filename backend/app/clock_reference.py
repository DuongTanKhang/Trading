"""Read-only SNTP corroboration. Unauthenticated NTP is not a security authority."""
import socket
import struct
import threading
import time
from .process_lock import FileLock
from . import demo_state as state
from .research_evidence import EvidenceStore

NTP_EPOCH=2208988800


def probe(host="time.windows.com", timeout=2):
    samples=[]
    for _ in range(3):
        packet=bytearray(48);packet[0]=0x23
        sent=time.time(); ntp=sent+NTP_EPOCH
        struct.pack_into("!II",packet,40,int(ntp),int((ntp%1)*2**32))
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as sock:
            sock.settimeout(timeout);sock.connect((host,123));sock.send(packet)
            reply=sock.recv(512);received=time.time()
        if len(reply)<48 or reply[0]>>6==3 or reply[0]&7!=4 or not 1<=reply[1]<=15 or reply[24:32]!=packet[40:48]:
            raise ValueError("INVALID_NTP_RESPONSE")
        def stamp(pos):
            sec,frac=struct.unpack_from("!II",reply,pos)
            return sec-NTP_EPOCH+frac/2**32
        t2,t3=stamp(32),stamp(40)
        delay=(received-sent)-(t3-t2)
        if not 0<=delay<=1 or t3<t2:raise ValueError("NTP_DELAY_UNCERTAIN")
        samples.append(((t2-sent)+(t3-received))/2*1000)
    if max(samples)-min(samples)>500:raise ValueError("NTP_SAMPLES_DISAGREE")
    offset=sorted(samples)[1]
    if abs(offset)>1000:raise ValueError("SYSTEM_CLOCK_OFFSET_TOO_LARGE")
    return {"status":"VERIFIED","source":"SNTP_UNAUTHENTICATED","host":host,
            "offset_ms":round(offset,2),"samples_ms":[round(x,2) for x in samples],
            "checked_at_msc":int(time.time()*1000)}


_thread=None
_guard=threading.Lock()
_retry_after=0

def start_clock_probe():
    """One process owns the optional network probe; never call MT5 from this thread."""
    global _thread,_retry_after
    with _guard:
        if _thread and _thread.is_alive():return
        if time.monotonic()<_retry_after:return
        _retry_after=time.monotonic()+30
        def run():
            lock=FileLock(state.ROOT/"clock-reference.guard")
            if not lock.acquire():return
            try:
                store=EvidenceStore()
                while True:
                    try:
                        result=probe()
                        store.put("clock","system","sntp",result)
                        retry_seconds=900
                    except (OSError,ValueError,TimeoutError) as exc:
                        known={"INVALID_NTP_RESPONSE","NTP_DELAY_UNCERTAIN","NTP_SAMPLES_DISAGREE","SYSTEM_CLOCK_OFFSET_TOO_LARGE"}
                        reason=str(exc) if isinstance(exc,ValueError) and str(exc) in known else "NTP_UNAVAILABLE"
                        store.put("clock","system","sntp",{"status":"UNVERIFIED","reason":reason,
                                  "checked_at_msc":int(time.time()*1000)})
                        retry_seconds=30
                    time.sleep(retry_seconds)
            finally:lock.release()
        _thread=threading.Thread(target=run,name="clock-reference",daemon=True);_thread.start()
