# =====================================================================
#  monitor3.py - Widget theo dõi CPU / RAM / Mạng
#  + 3 nút: Tiến trình người dùng | Tiến trình hệ thống | Cảnh báo
#  Chạy trên Linux (cần NetworkManager để kiểm tra WiFi/LAN).
# =====================================================================

# ---------- 1. NHẬP THƯ VIỆN ----------
import tkinter as tk          # Thư viện làm giao diện cửa sổ (có sẵn trong Python)
from tkinter import ttk       # Bộ widget "đẹp hơn" của tkinter, ở đây dùng cho bảng Treeview
import psutil                 # Đọc thông tin hệ thống: CPU, RAM, tiến trình, mạng
import time                   # Lấy thời gian hiện tại (tính tốc độ mạng, ghi giờ cảnh báo)
import subprocess             # Chạy lệnh terminal (ở đây dùng lệnh nmcli)
import os                     # Biến môi trường + đường dẫn file
import getpass                # Lấy tên user đang đăng nhập
import socket                 # Tra tên miền từ địa chỉ IP
import ipaddress              # Phân biệt IP nội bộ hay IP ngoài Internet
import threading              # Chạy việc chậm ở luồng riêng để giao diện không bị đứng
import queue                  # Hàng đợi an toàn giữa luồng chính và luồng tra tên miền
import traceback              # In chi tiết lỗi ra terminal để dễ tìm nguyên nhân
from collections import deque # Danh sách có giới hạn độ dài (tự bỏ phần tử cũ nhất)

# =====================================================================
#  CẤU HÌNH - bạn có thể chỉnh ở đây
# =====================================================================

# True  = cắm dây LAN là báo "an toàn" luôn, kể cả khi WiFi cũng đang bật.
# False = nếu WiFi đang bật thì kiểm tra WiFi trước, chỉ khi không có WiFi mới xét dây LAN.
PRIORITIZE_WIRED = True

# --- Ngưỡng để ghi cảnh báo (chỉnh cho hợp máy của bạn) ---
TICK_MS = 2000                  # Cứ 2 giây quét tiến trình + kiểm tra cảnh báo 1 lần
CPU_HIGH = 80.0                 # CPU của 1 tiến trình >= 80% (thang 0-100% toàn máy) là "cao"
CPU_HIGH_TICKS = 3              # ...và phải cao liên tục 3 lần quét (~6 giây) mới cảnh báo
RAM_HIGH_PCT = 25.0             # 1 tiến trình chiếm >= 25% tổng RAM là "quá nhiều"
RAM_GROW_MB = 300.0             # RAM của 1 tiến trình tăng >= 300 MB trong ~10 giây là "tăng nhanh"
CONN_MANY = 30                  # >= 30 kết nối ra Internet cùng lúc là "quá nhiều"
UP_HIGH = 2 * 1024 * 1024       # Tổng tốc độ TẢI LÊN >= 2 MB/s (dấu hiệu gửi dữ liệu đi)
DOWN_HIGH = 10 * 1024 * 1024    # Tổng tốc độ TẢI XUỐNG >= 10 MB/s
NET_TICKS = 3                   # Mạng cao liên tục 3 lần quét mới cảnh báo

# Màu dùng chung
BG = "#111418"                  # Nền tối
BTN_BG = "#1d232a"              # Nền nút bình thường
BTN_ALERT_BG = "#c0392b"        # Nền nút Cảnh báo khi có cảnh báo mới (đỏ)
ACTIVE_BG = "#e67e22"           # Nền nút của trang ĐANG ĐƯỢC CHỌN (cam)
WIN_W, WIN_H = 900, 520         # Kích thước cửa sổ quản lý (rộng, cao), chung cho cả 3 trang

# =====================================================================
#  2. TẠO CỬA SỔ CHÍNH
# =====================================================================

root = tk.Tk()                           # Tạo cửa sổ gốc của chương trình
root.overrideredirect(True)              # Bỏ thanh tiêu đề + viền cửa sổ (giống widget nổi)
root.attributes("-topmost", True)        # Luôn nằm trên các cửa sổ khác
root.configure(bg=BG)                    # Màu nền tối

# ---------- 2.1. Nhãn hiển thị CPU / RAM / Tốc độ mạng ----------
# Text để trống, hàm update() bên dưới sẽ điền số liệu mỗi giây.
label = tk.Label(root, text="tiến trình", justify="left", font=("Dejavu Sans Mono", 10),
                 fg="#e6e6e6", bg=BG, padx=12, pady=8)
label.pack()

# ---------- 2.2. Dòng trạng thái mạng (WiFi hoặc LAN) ----------
# Chỉ có 1 dòng, hàm check_wifi() sẽ đổi chữ + màu của nó.
wifi_label = tk.Label(root, text="Mạng: đang kiểm tra...", font=("Dejavu Sans Mono", 9),
                      fg="#8a949e", bg="#1a1f25", width=30, anchor="w", padx=8, pady=4)
wifi_label.pack(fill="x", padx=12, pady=(0, 8))

# ---------- 2.3. Nút DUY NHẤT ở cửa sổ chính ----------
# Bấm vào sẽ mở cửa sổ quản lý (có 3 nút chuyển trang bên trong: người dùng / hệ thống / cảnh báo).
# lambda dùng để "gọi hàm sau" vì open_manager chưa được định nghĩa ở dòng này.
btn = tk.Button(root, text="quản lý tiến trình", command=lambda: open_manager(),
                bg=BTN_BG, fg="#e6e6e6", activebackground="#2a323b",
                activeforeground="#ffffff", relief="flat", bd=0)
btn.pack(fill="x", padx=12, pady=(0, 8))

# ---------- 2.4. Biến lưu số liệu mạng lần đo trước (cho nhãn CPU/RAM/Mạng) ----------
# Để tính tốc độ = (số byte bây giờ - số byte lần trước) / thời gian giữa 2 lần đo.
last_net = psutil.net_io_counters()      # Tổng số byte đã gửi/nhận từ lúc bật máy
last_time = time.time()                  # Thời điểm của lần đo trước
psutil.cpu_percent(None)                 # Gọi mồi 1 lần: lần gọi đầu tiên luôn trả về 0

def fmt_speed(b):
    """Đổi số byte/giây thành chuỗi dễ đọc: B/s, KB/s, MB/s, GB/s."""
    for unit in ["B/s", "KB/s", "MB/s"]:
        if b < 1024:                      # Nhỏ hơn 1024 thì dùng đơn vị này
            return f"{b:6.1f} {unit}"
        b /= 1024                         # Ngược lại chia 1024 rồi thử đơn vị lớn hơn
    return f"{b:6.1f} GB/s"

# =====================================================================
#  3. VỊ TRÍ & KÉO THẢ CỬA SỔ
# =====================================================================

def place_bottom_right():
    """Đặt cửa sổ ở góc dưới bên phải màn hình. Chỉ gọi 1 lần lúc khởi động."""
    root.update_idletasks()               # Bắt tkinter tính xong kích thước các widget
    w = root.winfo_reqwidth()             # Chiều rộng cần thiết
    h = root.winfo_reqheight()            # Chiều cao cần thiết
    x = root.winfo_screenwidth() - w - 40   # Cách mép phải 40 px
    y = root.winfo_screenheight() - h - 60  # Cách mép dưới 60 px
    root.geometry(f"{w}x{h}+{x}+{y}")     # Định dạng: RộngxCao+X+Y

# Lưu vị trí chuột lúc bắt đầu kéo
drag = {"x": 0, "y": 0}

def start_drag(e):
    """Khi nhấn chuột trái: ghi nhớ chuột đang nằm ở đâu trong cửa sổ."""
    drag["x"], drag["y"] = e.x, e.y

def on_drag(e):
    """Khi giữ chuột trái và di chuyển: dời cửa sổ theo chuột."""
    x = root.winfo_x() + e.x - drag["x"]
    y = root.winfo_y() + e.y - drag["y"]
    root.geometry(f"+{x}+{y}")            # Chỉ đổi vị trí, không đổi kích thước

# Gắn sự kiện chuột cho cả 2 nhãn (vì cửa sổ không có thanh tiêu đề để kéo)
for wd in (label, wifi_label):
    wd.bind("<ButtonPress-1>", start_drag)        # Nhấn chuột trái -> bắt đầu kéo
    wd.bind("<B1-Motion>", on_drag)               # Giữ chuột trái + di chuyển -> kéo
    wd.bind("<Button-3>", lambda e: root.destroy())  # Nhấn chuột PHẢI -> tắt chương trình

# =====================================================================
#  4. NHẬN DIỆN TIẾN TRÌNH ĐÁNG NGHI (theo tên + đường dẫn file)
# =====================================================================

procs = {}                                # {pid: đối tượng Process} đã "mồi" CPU
ncpu = psutil.cpu_count() or 1            # Số nhân CPU (để quy CPU% về thang 0-100%)
ram_total = psutil.virtual_memory().total # Tổng RAM (byte) để tính % RAM của từng tiến trình
me = getpass.getuser()                    # Tên user hiện tại: tiến trình của user này = "người dùng"

# --- Các danh sách dấu hiệu đáng nghi ---
SUS_DIRS = ("/tmp/", "/dev/shm/", "/var/tmp/")   # Thư mục tạm, malware hay thả file vào đây
MINER_NAMES = ("xmrig", "kinsing", "kdevtmpfsi", "minerd", "cpuminer")  # Tên phần mềm đào coin
FAKE_SYS = ("kworker", "ksoftirqd", "kthreadd", "migration", "systemd", "sshd")  # Tên hay bị giả mạo
SYS_PATHS = ("/usr/", "/lib/", "/bin/", "/sbin/")  # Nơi file hệ thống THẬT nằm

def suspicious_reason(p, name):
    """
    Kiểm tra 1 tiến trình có đáng nghi không (chỉ dựa vào TÊN và ĐƯỜNG DẪN FILE).
    Trả về: (mức_độ, lý_do). Nếu bình thường trả về ("", "").
    Đây là heuristic (đoán theo dấu hiệu), KHÔNG phải antivirus thật.
    """
    try:
        exe = p.exe()                     # Đường dẫn file đang chạy, vd /usr/bin/firefox
    except (psutil.AccessDenied, psutil.NoSuchProcess):
        exe = ""                          # Không đọc được thì coi như rỗng
    n = (name or "").lower()              # Tên tiến trình viết thường để so sánh

    # Dấu hiệu 1: file gốc đã bị xóa nhưng tiến trình vẫn chạy -> malware tự xóa để ẩn mình.
    # Lưu ý: psutil bản mới TỰ CẮT đuôi " (deleted)" khỏi đường dẫn, nên không thể chỉ dựa vào đuôi chữ đó.
    # Cách chắc hơn: đường dẫn exe có nhưng file không còn tồn tại trên đĩa -> đã bị xóa.
    if exe.endswith("(deleted)") or (exe and not os.path.exists(exe)):
        return "CAO", "File gốc đã bị xóa"
    # Dấu hiệu 2: chạy từ thư mục tạm (AppImage hợp lệ cũng chạy kiểu này nên chỉ để mức TRUNG BÌNH)
    if exe.startswith(SUS_DIRS):
        return "TRUNG BÌNH", "Chạy từ thư mục tạm"
    # Dấu hiệu 3: đường dẫn chứa "/." tức là có thư mục ẩn (hay báo nhầm với ~/.local, ~/.cache)
    if "/." in exe:
        return "THẤP", "Chạy từ thư mục ẩn"
    # Dấu hiệu 4: tên giống phần mềm đào coin
    if any(m in n for m in MINER_NAMES):
        return "CAO", "Tên giống phần mềm đào coin"
    # Dấu hiệu 5: tên giống tiến trình hệ thống nhưng file không nằm ở thư mục hệ thống
    if exe and n.startswith(FAKE_SYS) and not exe.startswith(SYS_PATHS):
        return "CAO", "Giả tên tiến trình hệ thống"
    # Dấu hiệu 6: kworker thật là luồng kernel nên KHÔNG có file exe; có exe nghĩa là hàng giả
    if n.startswith("kworker") and exe:
        return "CAO", "Giả luồng kernel"
    return "", ""                         # Không có dấu hiệu nào -> bình thường

# =====================================================================
#  5. THÔNG TIN MẠNG CỦA TIẾN TRÌNH (kết nối + tên miền)
# =====================================================================

# Cổng hay bị dùng để kết nối tới pool đào coin
MINING_PORTS = {3333, 4444, 5555, 7777, 14433, 14444, 45700}
# Cổng thông dụng của các dịch vụ bình thường (web, DNS, SSH, mail, NTP...)
COMMON_PORTS = {80, 443, 53, 22, 123, 143, 465, 587, 993, 995}

def is_external(ip):
    """True nếu IP nằm ngoài Internet; False nếu là IP nội bộ / loopback / không hợp lệ."""
    try:
        a = ipaddress.ip_address(ip)
        return not (a.is_private or a.is_loopback or a.is_link_local or a.is_unspecified)
    except ValueError:
        return False                      # Chuỗi không phải IP -> coi như không phải ngoài Internet

def snapshot_conns():
    """
    Lấy MỘT LẦN toàn bộ kết nối mạng của cả máy rồi gom theo PID.
    Trả về: {pid: [(ip_đích, cổng_đích, trạng_thái), ...]}
    (Gọi 1 lần cho cả máy nhanh hơn nhiều so với hỏi từng tiến trình.)
    Lưu ý: không chạy bằng quyền root thì chỉ thấy kết nối của tiến trình của chính bạn.
    """
    by_pid = {}
    try:
        conns = psutil.net_connections(kind="inet")   # inet = TCP/UDP, IPv4 + IPv6
    except (psutil.AccessDenied, OSError):
        return by_pid                                 # Không đọc được -> trả về rỗng
    for c in conns:
        if c.pid is None or not c.raddr:   # Không biết PID hoặc không có đầu bên kia -> bỏ qua
            continue
        by_pid.setdefault(c.pid, []).append((c.raddr.ip, c.raddr.port, c.status))
    return by_pid

# --- Tra tên miền ở luồng riêng (gethostbyaddr có thể chậm vài giây) ---
host_cache = {}                           # {ip: tên_miền}; "" nghĩa là đã thử nhưng không tra được
dns_requested = set()                     # Các IP đã được xếp hàng, để không xếp trùng
dns_queue = queue.Queue()                 # Hàng đợi IP chờ tra

def resolve_host(ip):
    """Tra ngược IP -> tên miền, có nhớ kết quả (cache). Có thể chậm -> chỉ gọi ở luồng phụ."""
    if ip in host_cache:
        return host_cache[ip]
    try:
        host = socket.gethostbyaddr(ip)[0]
    except Exception:
        host = ""
    host_cache[ip] = host
    return host

def dns_worker():
    """Luồng nền: lấy IP từ hàng đợi và tra tên miền lần lượt, bảng sẽ tự hiện tên ở lần làm mới sau."""
    while True:
        ip = dns_queue.get()              # Chờ tới khi có IP mới
        resolve_host(ip)

# daemon=True: tắt chương trình thì luồng này tự tắt theo
threading.Thread(target=dns_worker, daemon=True).start()

def dest_label(ip, port):
    """
    Tạo chuỗi "điểm đến" cho 1 kết nối, vd "sg-in-f100.1e100.net:443".
    Nếu chưa tra được tên miền thì hiện IP trước (luồng nền sẽ tra, lần làm mới sau tự đổi thành tên).
    """
    if ip not in dns_requested:           # Chưa tra tên miền của IP này -> nhờ luồng nền tra
        dns_requested.add(ip)
        dns_queue.put(ip)
    shown = host_cache.get(ip) or ip      # Có tên miền thì hiện tên, chưa có thì hiện IP
    return f"{shown}:{port}"

def dest_list(ext):
    """Bỏ các kết nối trùng (cùng IP + cổng), giữ nguyên thứ tự. Trả về [(ip, cổng, trạng_thái), ...]."""
    seen, out = set(), []
    for ip, port, status in ext:
        if (ip, port) in seen:
            continue
        seen.add((ip, port))
        out.append((ip, port, status))
    return out

def conn_flags(ip, port):
    """Đánh giá 1 kết nối (ip, port) và trả về câu nhận xét."""
    try:
        a = ipaddress.ip_address(ip)
        # IP nội bộ (192.168.x.x, 10.x.x.x...) hoặc loopback (127.0.0.1) -> bình thường
        if a.is_private or a.is_loopback:
            return "Mạng nội bộ (bình thường)"
    except ValueError:
        pass                              # IP không hợp lệ thì bỏ qua bước này

    flags = []
    if port in MINING_PORTS:
        flags.append("CỔNG HAY DÙNG ĐỂ ĐÀO COIN")
    elif port not in COMMON_PORTS:
        flags.append("Cổng lạ")
    return ", ".join(flags) if flags else "Cổng thông thường"

# =====================================================================
#  6. THU THẬP DỮ LIỆU + GHI CẢNH BÁO (chạy 1 lần mỗi TICK_MS cho cả 3 cửa sổ)
# =====================================================================
# Ý tưởng: chỉ có MỘT nơi quét tiến trình (hàm collect). Kết quả lưu vào `snapshot`;
# 2 bảng tiến trình và bảng cảnh báo chỉ ĐỌC từ đó. Nếu mỗi cửa sổ tự gọi cpu_percent
# riêng thì chúng sẽ "giành" mốc đo của nhau và ra số CPU sai.

snapshot = []                             # Kết quả quét mới nhất: danh sách dict, mỗi dict = 1 tiến trình
alerts = deque(maxlen=500)                # Danh sách cảnh báo, giữ tối đa 500 cái mới nhất
alert_version = 0                         # Tăng mỗi khi danh sách đổi -> cửa sổ biết cần vẽ lại
unread = 0                                # Số cảnh báo chưa xem (hiện trên nút)
susp_cache = {}                           # {(pid, tên): (mức, lý do)} - kiểm tra file chỉ làm 1 lần/tiến trình
ram_hist = {}                             # {pid: deque các mẫu RAM gần nhất} để phát hiện RAM tăng nhanh
streak = {}                               # {khóa: số lần quét liên tiếp thỏa điều kiện}
tick_net = psutil.net_io_counters()       # Mốc byte mạng của lần quét trước
tick_time = time.time()                   # Mốc thời gian của lần quét trước

def sustained(key, cond, need):
    """
    Đếm số lần quét LIÊN TIẾP mà điều kiện `cond` đúng.
    Chỉ trả về True ĐÚNG 1 LẦN: ngay khi đếm đạt `need`.
    Điều kiện hết đúng thì đếm về 0 -> lần sau vi phạm lại mới báo lại.
    => Không bị spam cùng 1 cảnh báo mỗi 2 giây.
    """
    if not cond:
        streak.pop(key, None)             # Hết vi phạm -> xóa bộ đếm
        return False
    streak[key] = streak.get(key, 0) + 1  # Vi phạm thêm 1 lần
    return streak[key] == need            # Chỉ True khi vừa chạm ngưỡng

def style_tabs():
    """
    Tô màu 3 nút chuyển trang trong cửa sổ quản lý:
      - Nút của trang ĐANG CHỌN        -> màu CAM
      - Nút Cảnh báo (khi có cái chưa xem và không đang chọn) -> màu ĐỎ + số lượng
      - Các nút còn lại                -> màu mặc định
    """
    for key, tab in manager["tabs"].items():
        if key == manager["current"]:
            bg, fg = ACTIVE_BG, "white"
        elif key == "alerts" and unread:
            bg, fg = BTN_ALERT_BG, "white"
        else:
            bg, fg = manager["tab_bg"], manager["tab_fg"]
        tab.config(bg=bg, fg=fg, activebackground=bg)
    if "alerts" in manager["tabs"]:
        manager["tabs"]["alerts"].config(text=f"Cảnh báo ({unread})" if unread else "Cảnh báo")

def update_alert_button():
    """Có cảnh báo chưa xem thì nút ở cửa sổ chính đổi đỏ + hiện số; đồng thời tô lại các nút tab."""
    btn.config(text=f"quản lý tiến trình ({unread})" if unread else "quản lý tiến trình",
               bg=BTN_ALERT_BG if unread else BTN_BG)
    if manager["tabs"]:
        style_tabs()

def add_alert(level, pid, name, reason):
    """Ghi nhận 1 cảnh báo: lưu vào danh sách (trong bộ nhớ, mất khi tắt chương trình) và cập nhật nút."""
    global unread, alert_version
    t = time.strftime("%Y-%m-%d %H:%M:%S")          # Giờ hiện tại
    alerts.append((t, level, pid, name, reason))
    alert_version += 1
    unread += 1
    update_alert_button()

def collect():
    """
    Quét tất cả tiến trình và trả về danh sách dict:
      pid, name, cpu (%), ram (MB), kind ("user"/"system"), ext (kết nối ra Internet), p (đối tượng Process)
    Tiến trình MỚI xuất hiện chỉ được "mồi" CPU ở lần này, sẽ có số đo ở lần quét sau.
    """
    conns = snapshot_conns()              # Toàn bộ kết nối mạng, gom theo PID
    rows, alive = [], set()               # alive = các PID còn sống ở lần quét này

    # Chỉ lấy sẵn 4 thông tin cần thiết để quét nhanh
    for p in psutil.process_iter(["pid", "name", "username", "memory_info"]):
        info = p.info
        pid = info["pid"]
        alive.add(pid)

        # psutil tính CPU% = chênh lệch giữa 2 lần gọi, nên lần đầu chỉ đặt mốc
        if pid not in procs:
            procs[pid] = p
            try:
                p.cpu_percent(None)
            except Exception:
                pass
            continue

        try:
            cpu = procs[pid].cpu_percent(None) / ncpu     # Chia số nhân để ra thang 0-100%
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue                                      # Vừa tắt / không đủ quyền -> bỏ qua

        mi = info["memory_info"]                          # None nếu không đủ quyền đọc
        rss_mb = mi.rss / 1048576 if mi else 0.0          # RSS = RAM thật đang dùng, đổi ra MB
        # Cùng tên user đăng nhập = tiến trình của người dùng; còn lại (root, daemon...) = hệ thống
        kind = "user" if info["username"] == me else "system"
        ext = [c for c in conns.get(pid, []) if is_external(c[0])]   # Chỉ giữ kết nối ra Internet

        rows.append({"pid": pid, "name": info["name"] or "?", "cpu": cpu,
                     "ram": rss_mb, "kind": kind, "ext": ext, "p": p})

    # Dọn dữ liệu của các tiến trình đã tắt khỏi bộ nhớ, tránh phình to
    for d in (procs, ram_hist):
        for pid in list(d):
            if pid not in alive:
                del d[pid]
    for k in list(susp_cache):
        if k[0] not in alive:
            del susp_cache[k]
    for k in list(streak):
        if k[0] != 0 and k[0] not in alive:   # PID 0 dùng cho cảnh báo toàn hệ thống nên giữ lại
            del streak[k]
    return rows

def detect(rows, up, down):
    """
    Duyệt từng tiến trình và ghi cảnh báo nếu có hành vi giống virus / quá tải:
      1. Tên/đường dẫn đáng nghi (chạy 1 lần cho mỗi tiến trình)
      2. CPU cao liên tục              (đào coin, vòng lặp vô hạn)
      3. Chiếm quá nhiều RAM
      4. RAM tăng vọt trong vài giây   (ransomware/malware giải nén, rò rỉ bộ nhớ)
      5. Quá nhiều kết nối ra Internet (quét mạng, botnet, DDoS)
      6. Kết nối tới cổng của pool đào coin
      7. Tổng tải lên / tải xuống của cả máy quá cao
    `up`, `down` là tốc độ mạng của cả máy (byte/giây).
    """
    for r in rows:
        pid, name = r["pid"], r["name"]

        # --- 1. Tên/đường dẫn đáng nghi: chỉ kiểm tra 1 lần rồi nhớ kết quả ---
        key = (pid, name)
        if key not in susp_cache:
            susp_cache[key] = suspicious_reason(r["p"], name)
            level, reason = susp_cache[key]
            if reason:
                add_alert(level, pid, name, reason)
        r["sus"] = susp_cache[key][1]     # Lý do (rỗng nếu bình thường) để bảng tô đỏ dòng

        # --- 2. CPU cao liên tục ---
        if sustained((pid, "cpu"), r["cpu"] >= CPU_HIGH, CPU_HIGH_TICKS):
            secs = CPU_HIGH_TICKS * TICK_MS // 1000
            add_alert("TRUNG BÌNH", pid, name,
                      f"CPU cao liên tục: {r['cpu']:.0f}% trong ~{secs} giây")

        # --- 3. Chiếm quá nhiều RAM ---
        ram_pct = r["ram"] * 1048576 / ram_total * 100     # % RAM của tiến trình này
        if sustained((pid, "ram"), ram_pct >= RAM_HIGH_PCT, 1):
            add_alert("THẤP", pid, name,
                      f"Dùng nhiều RAM: {r['ram']:.0f} MB ({ram_pct:.0f}% tổng RAM)")

        # --- 4. RAM tăng nhanh: so mẫu mới nhất với mẫu cách đây ~10 giây (6 mẫu) ---
        hist = ram_hist.setdefault(pid, deque(maxlen=6))
        hist.append(r["ram"])
        grew = hist[-1] - hist[0]
        if sustained((pid, "ramgrow"), len(hist) == 6 and grew >= RAM_GROW_MB, 1):
            add_alert("TRUNG BÌNH", pid, name,
                      f"RAM tăng nhanh: +{grew:.0f} MB trong ~{(len(hist) - 1) * TICK_MS // 1000} giây")

        # --- 5. Quá nhiều kết nối ra Internet ---
        n_ext = len(r["ext"])
        if sustained((pid, "conn"), n_ext >= CONN_MANY, 1):
            add_alert("TRUNG BÌNH", pid, name, f"Quá nhiều kết nối ra Internet: {n_ext}")

        # --- 6. Kết nối tới cổng pool đào coin ---
        mining = any(c[1] in MINING_PORTS for c in r["ext"])
        if sustained((pid, "mine"), mining, 1):
            add_alert("CAO", pid, name, "Đang nối tới cổng hay dùng để đào coin")

    # --- 7. Mạng của cả máy (psutil KHÔNG cho biết từng tiến trình dùng bao nhiêu byte) ---
    # Nên khi tổng tốc độ cao, ta liệt kê vài tiến trình đang có nhiều kết nối nhất làm "nghi vấn".
    top = sorted(rows, key=lambda r: len(r["ext"]), reverse=True)[:3]
    suspects = ", ".join(f"{r['name']}({len(r['ext'])} kết nối)" for r in top if r["ext"]) or "không rõ"
    if sustained((0, "up"), up >= UP_HIGH, NET_TICKS):
        add_alert("TRUNG BÌNH", 0, "(toàn máy)",
                  f"Tải LÊN cao: {fmt_speed(up).strip()}. Nghi vấn: {suspects}")
    if sustained((0, "down"), down >= DOWN_HIGH, NET_TICKS):
        add_alert("THẤP", 0, "(toàn máy)",
                  f"Tải XUỐNG cao: {fmt_speed(down).strip()}. Nghi vấn: {suspects}")

# Trạng thái của cửa sổ quản lý (1 cửa sổ, 3 trang):
#   win     = cửa sổ Toplevel (None = chưa mở)
#   pages   = {"user"/"system"/"alerts": (frame, hàm làm mới)}
#   tabs    = {"user"/"system"/"alerts": nút chuyển trang}
#   current = trang đang hiển thị (mặc định là tiến trình người dùng)
manager = {"win": None, "pages": {}, "tabs": {}, "current": "user", "tab_bg": None, "tab_fg": None}

def tick():
    """Vòng lặp chính mỗi TICK_MS: quét -> phát hiện cảnh báo -> vẽ lại các cửa sổ đang mở."""
    global snapshot, tick_net, tick_time

    # Tốc độ mạng cả máy trong khoảng thời gian từ lần quét trước tới giờ
    now = time.time()
    net = psutil.net_io_counters()
    dt = max(now - tick_time, 0.001)      # max(...) tránh chia cho 0
    up = (net.bytes_sent - tick_net.bytes_sent) / dt
    down = (net.bytes_recv - tick_net.bytes_recv) / dt
    tick_net, tick_time = net, now

    rows = collect()                      # 1. Quét tiến trình
    detect(rows, up, down)                # 2. Ghi cảnh báo (cũng gắn r["sus"] cho từng dòng)
    snapshot = rows                       # 3. Lưu để các cửa sổ đọc

    # 4. Nếu cửa sổ quản lý đang MỞ thì chỉ vẽ lại TRANG ĐANG XEM (các trang khác khỏi tốn công)
    win = manager["win"]
    if win is not None and win.winfo_exists() and manager["pages"]:
        manager["pages"][manager["current"]][1]()     # [1] = hàm làm mới của trang đó

    root.after(TICK_MS, tick)             # Hẹn lần quét tiếp theo

# =====================================================================
#  7. CỬA SỔ BẢNG TIẾN TRÌNH (dùng chung cho "người dùng" và "hệ thống")
# =====================================================================

# (mã cột, tiêu đề, độ rộng, căn lề)  - anchor "e" = căn phải, "w" = căn trái
PROC_COLS = (("pid", "PID", 70, "e"),
             ("name", "Tên", 190, "w"),
             ("cpu", "CPU %", 70, "e"),
             ("ram", "RAM (MB)", 90, "e"),
             ("net", "Mạng", 90, "e"),
             ("dest", "Điểm đến", 270, "w"))

MAX_DEST_ROWS = 15                       # Mỗi tiến trình xổ xuống tối đa 15 điểm đến (còn lại gộp thành 1 dòng)

def build_proc_page(parent, kind):
    """
    Dựng 1 TRANG bảng tiến trình nằm trong cửa sổ quản lý `parent`.
    kind = "user" (của bạn) hoặc "system" (hệ thống). Trả về (frame, hàm_làm_mới).
    Cột "Điểm đến" của dòng tiến trình hiện điểm đến ĐẦU TIÊN; nếu còn điểm đến khác thì
    chúng xổ xuống thành các dòng con bên dưới.
    """
    win = tk.Frame(parent)                # Frame = "tờ giấy" chứa bảng; các trang sẽ đè lên nhau
    # Phần nằm dưới cùng (nút Kill) phải pack TRƯỚC với side="bottom" để bảng không đè lên nó
    # show="tree headings": hiện cột "cây" ở ngoài cùng (chứa mũi tên ▸/▾ để xổ xuống/thu lại) + hàng tiêu đề
    tree = ttk.Treeview(win, columns=[c[0] for c in PROC_COLS],
                        show="tree headings", height=18, selectmode="browse")
    tree.column("#0", width=28, minwidth=28, stretch=False)   # Cột mũi tên: hẹp thôi
    tree.heading("#0", text="")
    sort_state = {"key": "cpu", "rev": True}   # Đang sắp xếp theo cột nào, giảm dần hay tăng dần

    def set_sort(key):
        """Bấm vào tiêu đề cột: bấm lại cùng cột thì đảo chiều."""
        if sort_state["key"] == key:
            sort_state["rev"] = not sort_state["rev"]
        else:
            sort_state["key"] = key
            sort_state["rev"] = key not in ("name", "dest")   # Số: lớn trước; chữ: A-Z
        refresh()

    for col, text, width, anchor in PROC_COLS:
        tree.heading(col, text=text, command=lambda c=col: set_sort(c))
        tree.column(col, width=width, anchor=anchor)
    tree.tag_configure("sus", foreground="#e74c3c")   # Dòng tiến trình đáng nghi: chữ đỏ
    tree.tag_configure("bad", foreground="#e74c3c")   # Dòng điểm đến có cổng lạ / cổng đào coin: chữ đỏ

    if kind == "user":
        def kill_selected():
            """Kill tiến trình đang chọn. Bảng này chỉ chứa tiến trình của bạn nên không đụng tới hệ thống."""
            sel = tree.selection()
            if not sel:
                return                    # Chưa chọn dòng nào
            pid = int(sel[0].split("/")[0])   # Dòng con có id dạng "PID/ip:cổng" -> lấy phần PID phía trước
            try:
                psutil.Process(pid).kill()
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        tk.Button(win, text="Kill", command=kill_selected, bg="#c0392b", fg="white",
                  relief="flat").pack(side="bottom", pady=(0, 6))

    vsb = ttk.Scrollbar(win, orient="vertical", command=tree.yview)   # Thanh cuộn dọc
    tree.configure(yscrollcommand=vsb.set)
    vsb.pack(side="right", fill="y", pady=8, padx=(0, 8))
    tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)

    def sort_value(r, k):
        """Giá trị dùng để so sánh khi sắp xếp theo cột k."""
        if k == "name":
            return r["name"].lower()      # Không phân biệt hoa/thường
        if k == "net":
            return len(dest_list(r["ext"]))
        if k == "dest":
            d = dest_list(r["ext"])
            return dest_label(d[0][0], d[0][1]) if d else ""
        return r[k]                       # pid, cpu, ram là số sẵn

    def refresh():
        """
        Vẽ lại bảng từ `snapshot`. Cập nhật TẠI CHỖ (không xóa hết vẽ lại)
        để không mất vị trí cuộn, dòng đang chọn, hay trạng thái xổ/thu của từng tiến trình.
        """
        rows = [r for r in snapshot if r["kind"] == kind]   # Chỉ lấy đúng loại của trang này
        rows.sort(key=lambda r: sort_value(r, sort_state["key"]), reverse=sort_state["rev"])
        existing = set(tree.get_children())                 # Các dòng tiến trình đang có trên bảng
        wanted = {str(r["pid"]) for r in rows}              # Các dòng cần có
        for iid in existing - wanted:                       # Tiến trình đã tắt -> xóa dòng (kèm dòng con)
            tree.delete(iid)

        for i, r in enumerate(rows):
            iid = str(r["pid"])                             # Dùng PID làm id dòng
            dests = dest_list(r["ext"])                     # Các điểm đến (đã bỏ trùng)
            n = len(dests)
            # Điểm đến đầu tiên hiện thẳng trên dòng tiến trình cho đỡ trống chỗ
            first = ""
            first_bad = False
            if dests:
                ip0, port0, _st = dests[0]
                flag0 = conn_flags(ip0, port0)
                first_bad = flag0 != "Cổng thông thường"
                first = dest_label(ip0, port0) + (f"   ⚠ {flag0}" if first_bad else "")
            vals = (r["pid"], r["name"], f"{r['cpu']:.1f}", f"{r['ram']:.0f}",
                    f"{n} kết nối" if n else "-", first)
            # Đáng nghi hoặc điểm đến đầu có cổng lạ -> tô đỏ
            tags = ("sus",) if (r.get("sus") or first_bad) else ()
            if iid in existing:
                tree.item(iid, values=vals, tags=tags)      # Dòng cũ: chỉ đổi số liệu
            else:
                # open=False: dòng mới mặc định THU LẠI; bấm mũi tên ở đầu dòng để xổ các điểm đến còn lại
                tree.insert("", i, iid=iid, values=vals, tags=tags, open=False)
            tree.move(iid, "", i)                           # Đặt đúng thứ tự sắp xếp

            # --- Các dòng con = các điểm đến CÒN LẠI (điểm đến đầu đã hiện ở dòng trên) ---
            rest = dests[1:]
            want_kids = []
            for j, (ip, port, status) in enumerate(rest[:MAX_DEST_ROWS]):
                cid = f"{iid}/{ip}:{port}"                  # id dòng con
                flag = conn_flags(ip, port)                 # "Cổng thông thường" / "Cổng lạ" / "CỔNG HAY DÙNG ĐỂ ĐÀO COIN"
                bad = flag != "Cổng thông thường"
                text = dest_label(ip, port) + (f"   ⚠ {flag}" if bad else "")
                cvals = ("", "", "", "", status, text)      # Cột "Mạng" ở dòng con hiện trạng thái kết nối
                ctags = ("bad",) if bad else ()
                if tree.exists(cid):
                    tree.item(cid, values=cvals, tags=ctags)
                else:
                    tree.insert(iid, "end", iid=cid, values=cvals, tags=ctags)
                tree.move(cid, iid, j)
                want_kids.append(cid)
            if len(rest) > MAX_DEST_ROWS:                   # Còn dư thì gộp thành 1 dòng cuối
                mid = f"{iid}/more"
                mvals = ("", "", "", "", "", f"... và {len(rest) - MAX_DEST_ROWS} điểm đến khác")
                if tree.exists(mid):
                    tree.item(mid, values=mvals)
                else:
                    tree.insert(iid, "end", iid=mid, values=mvals)
                tree.move(mid, iid, MAX_DEST_ROWS)
                want_kids.append(mid)
            for cid in tree.get_children(iid):              # Xóa các điểm đến đã ngắt kết nối
                if cid not in want_kids:
                    tree.delete(cid)

    return win, refresh

# =====================================================================
#  8. CỬA SỔ CẢNH BÁO
# =====================================================================

LEVEL_COLORS = {"CAO": "#c0392b", "TRUNG BÌNH": "#d35400", "THẤP": "#9a7d0a"}   # Màu chữ theo mức

def build_alert_page(parent):
    """Dựng TRANG danh sách cảnh báo (mới nhất nằm trên cùng). Trả về (frame, hàm_làm_mới)."""
    win = tk.Frame(parent)

    cols = (("time", "Thời gian", 140, "w"), ("level", "Mức", 90, "w"),
            ("pid", "PID", 70, "e"), ("name", "Tên", 150, "w"),
            ("reason", "Lý do", 420, "w"))
    tree = ttk.Treeview(win, columns=[c[0] for c in cols], show="headings",
                        height=18, selectmode="browse")
    for col, text, width, anchor in cols:
        tree.heading(col, text=text)
        tree.column(col, width=width, anchor=anchor)
    for level, color in LEVEL_COLORS.items():
        tree.tag_configure(level, foreground=color)          # Mỗi mức 1 màu

    def clear_list():
        """Xóa danh sách trên màn hình (file log vẫn giữ nguyên)."""
        global alert_version
        alerts.clear()
        alert_version += 1
        refresh()
    tk.Button(win, text="Xóa danh sách", command=clear_list, bg=BTN_BG, fg="#e6e6e6",
              relief="flat").pack(side="bottom", pady=(0, 6))

    vsb = ttk.Scrollbar(win, orient="vertical", command=tree.yview)
    tree.configure(yscrollcommand=vsb.set)
    vsb.pack(side="right", fill="y", pady=8, padx=(0, 8))
    tree.pack(side="left", fill="both", expand=True, padx=(8, 0), pady=8)

    shown = {"version": -1}               # Phiên bản danh sách đang hiển thị (-1 = chưa vẽ lần nào)

    def refresh():
        """Chỉ vẽ lại khi có cảnh báo mới/xóa (so sánh số phiên bản) cho nhẹ máy."""
        global unread
        if shown["version"] != alert_version:
            tree.delete(*tree.get_children())
            for t, level, pid, name, reason in reversed(alerts):   # reversed = mới nhất lên đầu
                tree.insert("", "end", values=(t, level, pid, name, reason), tags=(level,))
            shown["version"] = alert_version
        if unread:                        # Cửa sổ đang mở = bạn đang nhìn thấy -> coi như đã xem
            unread = 0
            update_alert_button()

    return win, refresh

# =====================================================================
#  9. CỬA SỔ QUẢN LÝ: 3 NÚT CHUYỂN TRANG Ở TRÊN, NỘI DUNG Ở DƯỚI
# =====================================================================

def show_page(key):
    """Chuyển sang trang `key` ("user" | "system" | "alerts"): ẩn trang cũ, hiện trang mới, tô cam nút."""
    for frame, _fn in manager["pages"].values():
        frame.pack_forget()               # Ẩn tất cả các trang
    frame, refresh_fn = manager["pages"][key]
    frame.pack(fill="both", expand=True)  # Hiện trang được chọn
    manager["current"] = key
    style_tabs()                          # Nút của trang đang chọn -> màu cam
    refresh_fn()                          # Vẽ ngay, khỏi chờ lần quét sau

def close_manager():
    """
    Bấm dấu X của cửa sổ quản lý: HỦY cửa sổ và XÓA SẠCH trạng thái cũ.
    Việc xóa sạch rất quan trọng: nếu còn giữ tham chiếu tới nút/bảng đã bị hủy thì lần mở sau
    (hoặc vòng quét tick) có thể đụng vào chúng và hỏng. Nút "quản lý tiến trình" sẽ dựng cửa sổ MỚI ở lần bấm sau.
    """
    win = manager["win"]
    manager["win"] = None                 # Đặt None TRƯỚC khi hủy để tick() không động vào cửa sổ chết
    manager["pages"] = {}
    manager["tabs"] = {}
    manager["current"] = "user"
    if win is not None:
        try:
            win.destroy()
        except tk.TclError:
            pass                          # Cửa sổ đã bị hủy rồi thì thôi

def build_manager():
    """Dựng cửa sổ quản lý mới: hàng 3 nút ở trên, 3 trang nội dung ở dưới."""
    win = tk.Toplevel(root)
    win.title("quản lý tiến trình")
    win.protocol("WM_DELETE_WINDOW", close_manager)  # Bấm X -> gọi close_manager
    manager["win"] = win

    # Đặt cửa sổ ở GIỮA màn hình với kích thước cố định -> cả 3 trang luôn to bằng nhau,
    # và chắc chắn nằm trong màn hình (không bị lạc ra ngoài hay nằm khuất sau widget nhỏ).
    x = max((win.winfo_screenwidth() - WIN_W) // 2, 0)
    y = max((win.winfo_screenheight() - WIN_H) // 2, 0)
    win.geometry(f"{WIN_W}x{WIN_H}+{x}+{y}")
    win.minsize(700, 400)                            # Không cho kéo nhỏ hơn mức này

    # Hàng 3 nút xếp NGANG ở trên cùng: pack(side="left") xếp từ trái sang phải,
    # expand + fill="x" chia đều chiều rộng.
    bar = tk.Frame(win)
    bar.pack(fill="x", padx=8, pady=(8, 0))
    manager["tabs"] = {}
    for key, text in (("user", "Tiến trình người dùng"),
                      ("system", "Tiến trình hệ thống"),
                      ("alerts", "Cảnh báo")):
        t = tk.Button(bar, text=text, relief="flat", command=lambda k=key: show_page(k))
        t.pack(side="left", expand=True, fill="x", padx=2)
        manager["tabs"][key] = t
        manager["tab_bg"] = t.cget("bg")  # Nhớ màu mặc định của nút để trả lại khi không còn được chọn
        manager["tab_fg"] = t.cget("fg")

    # Khung chứa nội dung bên dưới hàng nút; 3 trang cùng nằm trong khung này
    content = tk.Frame(win)
    content.pack(fill="both", expand=True)
    manager["pages"] = {
        "user": build_proc_page(content, "user"),
        "system": build_proc_page(content, "system"),
        "alerts": build_alert_page(content),
    }
    show_page("user")                     # MẶC ĐỊNH: hiện tiến trình người dùng (nút cam)

    # Ép cửa sổ hiện ra và nằm trên cùng (làm sau khi dựng xong để chắc chắn được vẽ)
    win.update_idletasks()
    win.attributes("-topmost", True)
    win.deiconify()
    win.lift()
    win.focus_force()

def open_manager():
    """
    Hàm của nút "quản lý tiến trình".
      - Cửa sổ đang mở  -> chỉ đưa lên trên cùng, về trang người dùng.
      - Chưa mở / đã tắt -> dựng cửa sổ mới.
    Bọc try/except: nếu có lỗi bất ngờ thì IN RA TERMINAL (để biết nguyên nhân) và dọn sạch
    trạng thái, nên bấm lại nút lần nữa vẫn thử dựng lại được chứ không bị kẹt.
    """
    try:
        win = manager["win"]
        if win is not None and win.winfo_exists():
            win.deiconify()
            win.lift()
            win.focus_force()
            show_page("user")
        else:
            build_manager()
    except Exception:
        traceback.print_exc()             # In lỗi chi tiết ra terminal
        close_manager()                   # Dọn trạng thái hỏng để lần bấm sau thử lại từ đầu

# =====================================================================
#  10. KIỂM TRA MẠNG: WIFI HOẶC DÂY LAN
# =====================================================================

# Chỉ các chuẩn bảo mật này được coi là an toàn
SAFE_WIFI = {"WPA2", "WPA3"}

def get_link_types():
    """
    Hỏi NetworkManager xem máy đang kết nối bằng loại nào.
    Trả về tập hợp, vd {'ethernet'}, {'wifi'}, {'ethernet', 'wifi'} hoặc set() nếu không có.
    Lệnh dùng: nmcli -t -f TYPE,STATE dev
      -> mỗi dòng dạng "ethernet:connected" hoặc "wifi:disconnected"
    """
    env = dict(os.environ, LC_ALL="C")    # Ép nmcli in tiếng Anh để dễ so sánh chữ
    try:
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "TYPE,STATE", "dev"],
            text=True, timeout=3, env=env)
    except Exception:
        return set()                      # Không có nmcli / lỗi -> coi như không biết
    types = set()
    for line in out.splitlines():
        t, _, s = line.partition(":")     # Tách "ethernet:connected" thành "ethernet" và "connected"
        # startswith vì có thể là "connected" hoặc "connected (externally)"
        # "disconnected" KHÔNG bắt đầu bằng "connected" nên sẽ bị loại đúng
        if s.startswith("connected"):
            types.add(t)
    return types

def get_wifi_security():
    """
    Lấy chuẩn bảo mật của WiFi ĐANG KẾT NỐI.
    Trả về (tên_wifi, [các chuẩn bảo mật]) hoặc None nếu không đọc được.
    """
    env = dict(os.environ, LC_ALL="C")
    try:
        out = subprocess.check_output(
            ["nmcli", "-t", "-f", "IN-USE,SSID,SECURITY",
             "dev", "wifi", "list", "--rescan", "no"],   # --rescan no: không quét lại, dùng kết quả có sẵn
            text=True, timeout=3, env=env)
    except Exception:
        return None
    for line in out.splitlines():
        if line.startswith("*:"):         # Dấu * đánh dấu mạng đang dùng
            ssid, sec = line[2:].rsplit(":", 1)   # Tách tên và bảo mật ở dấu ":" cuối cùng
            ssid = ssid.replace("\\:", ":")       # nmcli viết ":" trong tên là "\:" -> trả lại
            tokens = [t for t in sec.split() if t != "802.1X"]  # Bỏ "802.1X" (WiFi doanh nghiệp)
            return ssid, tokens
    return None

def wifi_status():
    """
    Kiểm tra riêng WiFi và hiện kết quả lên nhãn.
    Trả về True nếu WiFi KHÔNG an toàn (để check_wifi ghi cảnh báo), ngược lại False.
    """
    info = get_wifi_security()
    if not info:
        wifi_label.config(text="WiFi: không đọc được", fg="#8a949e")
        return False
    ssid, tokens = info
    # Không có chuẩn bảo mật nào (WiFi mở) hoặc có chuẩn ngoài WPA2/WPA3 (WEP, WPA1...) -> không an toàn
    if not tokens or not set(tokens) <= SAFE_WIFI:
        wifi_label.config(text="WiFi không an toàn!", fg="#e74c3c")
        return True
    wifi_label.config(text="WiFi an toàn", fg="#ffffff")
    return False

def check_wifi():
    """
    Hàm chính cập nhật dòng trạng thái mạng, tự chạy lại mỗi 10 giây.
    Logic:
      - Nếu PRIORITIZE_WIRED = True và có dây LAN  -> báo an toàn luôn.
      - Nếu đang kết nối WiFi                       -> kiểm tra bảo mật WiFi.
      - Nếu chỉ có dây LAN (PRIORITIZE_WIRED=False) -> báo an toàn.
      - Không có gì                                 -> báo không có kết nối.
    Nếu WiFi không an toàn thì ghi thêm 1 cảnh báo (chỉ ghi 1 lần cho mỗi đợt dùng WiFi đó).
    """
    links = get_link_types()              # vd {'ethernet'} hoặc {'wifi'}
    has_wired = "ethernet" in links
    has_wifi = "wifi" in links
    unsafe = False                        # Mặc định coi là không có vấn đề

    if PRIORITIZE_WIRED and has_wired:
        wifi_label.config(text="Mạng dây (LAN): an toàn", fg="#ffffff")
    elif has_wifi:
        unsafe = wifi_status()
    elif has_wired:
        wifi_label.config(text="Mạng dây (LAN): an toàn", fg="#ffffff")
    elif not links:
        # Không đọc được gì (có thể chưa cài NetworkManager) -> thử đọc WiFi theo cách cũ
        unsafe = wifi_status()
    else:
        wifi_label.config(text="Không có kết nối mạng", fg="#8a949e")

    # sustained(..., 1) -> chỉ báo đúng lúc chuyển sang WiFi không an toàn, không báo lặp mỗi 10 giây
    if sustained((0, "wifi"), unsafe, 1):
        add_alert("TRUNG BÌNH", 0, "(WiFi)", "Đang dùng WiFi không an toàn (mở hoặc WEP/WPA1)")

    root.after(10000, check_wifi)         # Hẹn 10 giây sau chạy lại

# =====================================================================
#  11. CẬP NHẬT SỐ LIỆU MỖI GIÂY (nhãn CPU / RAM / Mạng ở cửa sổ chính)
# =====================================================================

def update():
    """Cập nhật CPU, RAM, tốc độ tải xuống mỗi 1 giây."""
    global last_net, last_time

    cpu = psutil.cpu_percent(None)        # % CPU tổng kể từ lần gọi trước
    ram = psutil.virtual_memory()         # Thông tin RAM (ram.percent = % đang dùng)

    # --- Tính tốc độ mạng tải xuống ---
    now = time.time()
    net = psutil.net_io_counters()
    dt = now - last_time                  # Số giây giữa 2 lần đo
    down = (net.bytes_recv - last_net.bytes_recv) / dt   # byte nhận thêm / giây
    last_net, last_time = net, now        # Lưu lại cho lần đo sau

    # Hiển thị lên nhãn (:5.1f = rộng 5 ký tự, 1 số lẻ -> các dòng thẳng hàng)
    label.config(text=(
        f"CPU: {cpu:5.1f}%\n"
        f"RAM: {ram.percent:5.1f}%\n"
        f"Toc do Mang:{fmt_speed(down)}"
    ))

    # Giữ nguyên vị trí hiện tại, chỉ cập nhật kích thước nếu nội dung đổi
    root.update_idletasks()
    w = root.winfo_reqwidth()
    h = root.winfo_reqheight()
    root.geometry(f"{w}x{h}+{root.winfo_x()}+{root.winfo_y()}")

    root.after(1000, update)              # Hẹn 1 giây sau chạy lại

# =====================================================================
#  12. KHỞI ĐỘNG CHƯƠNG TRÌNH
# =====================================================================

place_bottom_right()                      # Đặt cửa sổ ở góc dưới phải
root.attributes("-alpha", 0.85)           # Độ trong suốt 85%
collect()                                 # Quét mồi 1 lần: đặt mốc CPU cho mọi tiến trình đang chạy
update()                                  # Bắt đầu vòng cập nhật CPU/RAM/mạng
root.after(TICK_MS, tick)                 # Bắt đầu vòng quét tiến trình + cảnh báo (lần đầu sau 2 giây)
check_wifi()                              # Bắt đầu vòng kiểm tra WiFi/LAN
root.mainloop()                           # Giữ cửa sổ chạy, chờ sự kiện chuột/bàn phím
