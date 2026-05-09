import os
import sys
import time
import re
import json
import hashlib
import urllib.parse
import threading
import traceback
import subprocess
import shutil
import webbrowser
import pandas as pd
from datetime import datetime
from contextlib import asynccontextmanager

try:
    import winsound
except ImportError:
    winsound = None

# Web 框架相关依赖
from fastapi import FastAPI, BackgroundTasks
from fastapi.responses import HTMLResponse, FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn
import requests

# ==================== 全局配置 ====================
API_URL = os.getenv("MINIPROGRAM_API_URL", "https://example.com/api/sendOrder")
SECRET_KEY = os.getenv("MINIPROGRAM_SECRET_KEY", "")
EXCEL_FILE_PATH = os.getenv("ORDER_EXPORT_PATH", "订单数据.xlsx")
ERP_URL = os.getenv("ERP_URL", "https://erp.example.com")
FRONTEND_URL = os.getenv("FRONTEND_URL", "http://127.0.0.1:8000")
SOUND_DIR = os.path.join("订单提示声音", "订单提示声音")

# 抓取间隔（秒）
SCRAPE_INTERVAL = int(os.getenv("SCRAPE_INTERVAL", "30"))

# 全局状态变量
global_status = {
    "is_scraping": False,
    "last_scrape_time": "未开始",
    "scraped_count": 0,
    "current_action": "系统初始化...",
    "orders": [], # 存放最新抓取到的订单字典列表
    "pushed_order_sns": set(), # 记录已经推送过的订单号，避免重复推送
    "push_result": None, # 存放推送结果
    "pending_command": "idle", # 发给油猴脚本的指令
    "pending_command_id": 0,
    "running_command_id": None
}

PLATFORM_SOUND_ALIASES = {
    "抖": "抖音",
    "抖音": "抖音",
    "douyin": "抖音",
    "京": "京东",
    "京东": "京东",
    "jd": "京东",
    "淘": "淘宝",
    "淘宝": "淘宝",
    "天猫": "淘宝",
    "taobao": "淘宝",
    "tmall": "淘宝",
    "红": "小红书",
    "小红书": "小红书",
    "red": "小红书",
    "微": "微店",
    "微店": "微店",
    "weidian": "微店"
}

def get_base_dir():
    """兼容源码运行和 PyInstaller 打包后的目录定位。"""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates = [os.getcwd(), exe_dir, os.path.dirname(exe_dir)]
    else:
        src_dir = os.path.dirname(os.path.abspath(__file__))
        candidates = [os.getcwd(), src_dir]

    for candidate in candidates:
        if os.path.exists(os.path.join(candidate, "edge_profile")) or os.path.exists(os.path.join(candidate, "tampermonkey_script_5_9.js")):
            return candidate
    return candidates[0]


def get_sound_dir():
    return os.path.join(get_base_dir(), SOUND_DIR)


def normalize_platform_name(platform_name):
    platform_text = str(platform_name or "").strip()
    if not platform_text:
        return ""

    lowered = platform_text.lower()
    for alias, canonical in PLATFORM_SOUND_ALIASES.items():
        if alias.lower() in lowered:
            return canonical

    for alias, canonical in PLATFORM_SOUND_ALIASES.items():
        if alias in platform_text:
            return canonical

    return platform_text


def find_platform_sound_path(platform_name):
    sound_dir = get_sound_dir()
    normalized_platform = normalize_platform_name(platform_name)
    if not normalized_platform:
        return None

    direct_path = os.path.join(sound_dir, f"{normalized_platform}.wav")
    if os.path.exists(direct_path):
        return direct_path

    if not os.path.isdir(sound_dir):
        return None

    for file_name in os.listdir(sound_dir):
        if not file_name.lower().endswith(".wav"):
            continue
        platform_from_file = os.path.splitext(file_name)[0]
        if normalize_platform_name(platform_from_file) == normalized_platform:
            return os.path.join(sound_dir, file_name)

    return None


def play_platform_sounds_for_new_orders(new_orders):
    if winsound is None or not new_orders:
        return

    ordered_platforms = []
    seen_platforms = set()
    for order in new_orders:
        normalized_platform = normalize_platform_name(order.get("所属平台", ""))
        if not normalized_platform or normalized_platform in seen_platforms:
            continue
        sound_path = find_platform_sound_path(normalized_platform)
        if not sound_path:
            continue
        seen_platforms.add(normalized_platform)
        ordered_platforms.append((normalized_platform, sound_path))

    if not ordered_platforms:
        return

    def _play_worker():
        for platform_name, sound_path in ordered_platforms:
            try:
                print(f"[提示音] 播放平台提示音: {platform_name} -> {sound_path}")
                winsound.PlaySound(sound_path, winsound.SND_FILENAME)
            except Exception as e:
                print(f"[提示音] 播放失败: {platform_name} | {e}")

    threading.Thread(target=_play_worker, daemon=True).start()


def find_browser_executable():
    """优先使用 Edge，找不到再回退 Chrome。"""
    for command in ("msedge", "chrome"):
        path = shutil.which(command)
        if path:
            return path

    program_dirs = [
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
        os.environ.get("LOCALAPPDATA", "")
    ]
    relative_paths = [
        os.path.join("Microsoft", "Edge", "Application", "msedge.exe"),
        os.path.join("Google", "Chrome", "Application", "chrome.exe")
    ]

    for base in program_dirs:
        if not base:
            continue
        for rel in relative_paths:
            path = os.path.join(base, rel)
            if os.path.exists(path):
                return path
    return None


def launch_erp_browser():
    """启动带防后台休眠参数的专用浏览器窗口，减少必须手动点浏览器才执行的问题。"""
    browser_path = find_browser_executable()
    if not browser_path:
        webbrowser.open(FRONTEND_URL)
        webbrowser.open(ERP_URL)
        print("[!] 未找到 Edge/Chrome，可已用系统默认浏览器打开页面，但无法附加防休眠参数。")
        return

    base_dir = get_base_dir()
    browser_name = os.path.basename(browser_path).lower()
    profile_name = "chrome_profile" if "chrome" in browser_name and "edge" not in browser_name else "edge_profile"
    profile_dir = os.path.join(base_dir, profile_name)
    os.makedirs(profile_dir, exist_ok=True)

    args = [
        browser_path,
        f"--user-data-dir={profile_dir}",
        "--profile-directory=Default",
        "--no-first-run",
        "--no-default-browser-check",
        "--start-maximized",
        "--disable-background-timer-throttling",
        "--disable-backgrounding-occluded-windows",
        "--disable-renderer-backgrounding",
        "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling,TabFreeze",
        ERP_URL,
        FRONTEND_URL
    ]

    try:
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(f"[+] 已启动专用浏览器窗口: {browser_path}")
        print(f"[+] 浏览器用户目录: {profile_dir}")
    except Exception as e:
        print(f"[!] 启动专用浏览器失败: {e}")
        webbrowser.open(FRONTEND_URL)
        webbrowser.open(ERP_URL)


def launch_erp_browser_later(delay=2):
    def _worker():
        time.sleep(delay)
        launch_erp_browser()

    threading.Thread(target=_worker, daemon=True).start()


# ==================== 后端与推送逻辑 ====================

def push_orders_to_miniprogram(orders_list):
    """根据给定的订单列表，进行格式化和推送，完全复用之前调通的逻辑"""
    if not orders_list:
        return {"code": 400, "msg": "没有订单数据可推送"}
    
    orders_to_push = []
    for order in orders_list:
        # 接收油猴传来的 6 个字段，提取推送需要的字段
        order_dict = {
            "order_sn": str(order.get("订单号", "")).strip(),
            "nickname": str(order.get("用户昵称", "")).strip(),
            "phone": "", # 不抓手机号，传空
            "create_at": str(order.get("下单时间", "")).strip(),
            "order_source": str(order.get("所属平台", "")).strip()
        }
        json_str = json.dumps(order_dict, ensure_ascii=False, separators=(',', ':'))
        orders_to_push.append(json_str)

    # 生成 Sign 签名
    parts = []
    for i, json_str in enumerate(orders_to_push):
        key_encoded = urllib.parse.quote(f"orders[{i}]")
        val_encoded = urllib.parse.quote_plus(json_str)
        parts.append(f"{key_encoded}={val_encoded}")
        
    query_string = "&".join(parts)
    sign_raw_str = query_string + SECRET_KEY
    sign = hashlib.md5(sign_raw_str.encode('utf-8')).hexdigest().lower()

    # 构造 multipart/form-data 请求体
    files = [('sign', (None, sign))]
    for json_str in orders_to_push:
        files.append(('orders[]', (None, json_str)))

    try:
        response = requests.post(API_URL, files=files, timeout=30)
        try:
            res_data = response.json()
        except:
            res_data = response.text
        return {"code": response.status_code, "data": res_data}
    except Exception as e:
        return {"code": 500, "msg": str(e)}


# ==================== 定时器后台线程 ====================
# 【完全移除Playwright】只保留每30秒给前端和油猴下发一次指令的功能

def run_timer_loop():
    """在独立线程中运行的纯倒计时脚本，并自动推送数据"""
    while True:
        # 倒计时
        for rem in range(SCRAPE_INTERVAL, 0, -1):
            global_status["current_action"] = f"倒计时 {rem} 秒后自动【查询+展开】并【推送新订单】"
            time.sleep(1)
            
        # 1. 倒计时结束，筛选出尚未推送过的新订单
        if global_status["orders"]:
            new_orders_to_push = [
                order for order in global_status["orders"] 
                if order.get("订单号") not in global_status["pushed_order_sns"]
            ]
            
            if new_orders_to_push:
                global_status["current_action"] = f"发现 {len(new_orders_to_push)} 条新订单，正在自动推送到小程序..."
                play_platform_sounds_for_new_orders(new_orders_to_push)
                push_res = push_orders_to_miniprogram(new_orders_to_push)
                
                # 如果推送成功（或者你希望无论成功失败都记录，这里假设只要调用了就记录防止无限重试死循环）
                # 这里根据返回码简单判断，如果不是完全的异常，就把这些订单号加入已推送集合
                if push_res.get("code") in [200, "200", 0, "0"]: # 根据实际小程序API成功的状态码调整，一般是200
                    for order in new_orders_to_push:
                        global_status["pushed_order_sns"].add(order.get("订单号"))

                global_status["push_result"] = {
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "result": push_res,
                    "type": f"自动推送增量新订单 ({len(new_orders_to_push)}条)"
                }
            else:
                global_status["push_result"] = {
                    "time": datetime.now().strftime("%H:%M:%S"),
                    "result": {"msg": "暂无新订单，无需推送"},
                    "type": "静默检查"
                }
            # 短暂等待展示推送状态
            time.sleep(2)
        
        # 2. 触发新一轮指令
        global_status["pending_command_id"] = int(global_status.get("pending_command_id", 0)) + 1
        global_status["pending_command"] = "query_and_expand"
        global_status["current_action"] = f"已发送自动查询指令 #{global_status['pending_command_id']}，等待 ERP 浏览器执行..."
        
        # 给油猴脚本拉取指令的缓冲时间
        time.sleep(3)


def start_timer_thread():
    t = threading.Thread(target=run_timer_loop, daemon=True)
    t.start()


# ==================== FastAPI 后端服务 ====================

@asynccontextmanager
async def lifespan(app: FastAPI):
    # 启动时执行定时器线程
    start_timer_thread()
    yield

app = FastAPI(title="ERP自动化与推送系统", lifespan=lifespan)

# 允许跨域
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/api/get_command")
def get_command():
    """供油猴脚本轮询，获取 Python 下发的动作指令"""
    cmd = global_status.get("pending_command", "idle")
    return {
        "command": cmd,
        "command_id": global_status.get("pending_command_id", 0) if cmd != "idle" else None
    }

@app.post("/api/command_ack")
async def command_ack(data: dict):
    """油猴脚本确认收到/完成指令；只有 ERP 页面确认后才清空待执行指令。"""
    command_id = data.get("command_id")
    status = data.get("status", "")
    message = data.get("message", "")
    current_id = global_status.get("pending_command_id", 0)

    try:
        command_id_int = int(command_id)
    except (TypeError, ValueError):
        return {"code": 400, "msg": "command_id 无效"}

    if status == "started":
        if command_id_int == current_id:
            global_status["pending_command"] = "idle"
            global_status["running_command_id"] = command_id_int
            global_status["current_action"] = f"ERP 浏览器已接收指令 #{command_id_int}，正在抓取..."
        return {"code": 200, "msg": "started 已确认"}

    if status == "finished":
        if global_status.get("running_command_id") == command_id_int:
            global_status["running_command_id"] = None
            global_status["current_action"] = f"指令 #{command_id_int} 抓取完成，等待下一轮计时"
        return {"code": 200, "msg": "finished 已确认"}

    if status == "failed":
        if global_status.get("running_command_id") == command_id_int:
            global_status["running_command_id"] = None
        global_status["current_action"] = f"指令 #{command_id_int} 执行失败: {message}"
        return {"code": 200, "msg": "failed 已记录"}

    return {"code": 400, "msg": "status 无效"}

@app.post("/api/upload_orders")
async def upload_orders(data: dict):
    """供脚本上传抓取到的数据（支持翻页累加去重）"""
    if "orders" in data:
        new_orders = data["orders"]
        existing_sns = {str(o.get("订单号", "")) for o in global_status["orders"]}
        
        added_count = 0
        for no in new_orders:
            if str(no.get("订单号", "")) not in existing_sns:
                global_status["orders"].append(no)
                added_count += 1
                
        global_status["scraped_count"] = len(global_status["orders"])
        global_status["last_scrape_time"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        global_status["current_action"] = f"接收数据成功，本次新增 {added_count} 条，目前累计 {global_status['scraped_count']} 条"
        return {"code": 200, "msg": f"数据接收成功, 新增 {added_count} 条"}
    return {"code": 400, "msg": "数据格式不正确"}

@app.post("/api/clear_orders")
def clear_orders():
    """清空后台累计的数据"""
    global_status["orders"] = []
    global_status["scraped_count"] = 0
    global_status["pushed_order_sns"].clear() # 清空已推送记录，方便重新测试
    global_status["current_action"] = "数据已清空，等待重新抓取"
    return {"code": 200, "msg": "清空成功"}

@app.get("/api/download_excel")
def download_excel():
    """提供 Excel 文件下载"""
    if os.path.exists(EXCEL_FILE_PATH):
        return FileResponse(EXCEL_FILE_PATH, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="订单数据.xlsx")
    return {"code": 404, "msg": "文件不存在"}

@app.get("/api/status")
def get_status():
    """获取当前抓取状态和最新订单数据给前端展示"""
    # 返回前先将订单按时间倒序排序（下单时间最新的在最上面）
    # 假设“下单时间”格式为 "2026-03-27 11:39:01" 这种可以直接按字符串排序的格式
    sorted_orders = sorted(
        global_status["orders"], 
        key=lambda x: str(x.get("下单时间", "")), 
        reverse=True
    )
    
    # 构造一个新的字典返回给前端，不改变后端的 global_status["orders"] 本身（防止其他地方遍历出错）
    # 或者直接改变后端也行，这里选择只在展示时排序
    status_to_return = global_status.copy()
    status_to_return["orders"] = sorted_orders
    
    # 因为 set() 不能被 JSON 序列化，所以在返回前端时去掉 pushed_order_sns
    if "pushed_order_sns" in status_to_return:
        del status_to_return["pushed_order_sns"]
        
    return status_to_return

@app.post("/api/export_excel")
def export_excel():
    """手动导出 Excel 并在本地下载"""
    orders = global_status["orders"]
    if not orders:
        return {"code": 400, "msg": "当前没有抓取到数据，无法导出"}
    
    # 导出 Excel
    try:
        df = pd.DataFrame(orders)
        columns = ["所属平台", "用户昵称", "订单号", "下单时间", "产品规格", "实付金额"]
        df = df.reindex(columns=columns)
        df.to_excel(EXCEL_FILE_PATH, index=False)
        return {"code": 200, "msg": "导出成功！", "excel_path": os.path.abspath(EXCEL_FILE_PATH)}
    except Exception as e:
        return {"code": 500, "msg": f"导出 Excel 失败: {str(e)}"}

@app.post("/api/push_orders")
def push_orders():
    """手动触发推送到小程序"""
    orders = global_status["orders"]
    if not orders:
        return {"code": 400, "msg": "当前没有数据，无法推送"}
    
    push_res = push_orders_to_miniprogram(orders)
    
    # 记录结果
    global_status["push_result"] = {
        "time": datetime.now().strftime("%H:%M:%S"),
        "result": push_res,
        "type": "手动推送"
    }
    
    return {"code": 200, "msg": "推送完成！", "data": push_res}


# 提供前端页面
@app.get("/")
def get_index():
    html_content = """
    <!DOCTYPE html>
    <html lang="zh-CN">
    <head>
        <meta charset="UTF-8">
        <title>ERP 极速接收与推送面板</title>
        <link rel="stylesheet" href="https://unpkg.com/element-plus/dist/index.css" />
        <style>
            body { font-family: "Helvetica Neue", Helvetica, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "微软雅黑", Arial, sans-serif; background: #f5f7fa; margin: 0; padding: 20px; }
            #app { max-width: 1200px; margin: 0 auto; background: white; padding: 20px; border-radius: 8px; box-shadow: 0 2px 12px 0 rgba(0,0,0,.1); }
            .header-panel { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; padding: 15px; background: #ecf5ff; border-radius: 4px; }
            .status-text { font-size: 16px; color: #409EFF; font-weight: bold; }
            .sub-text { font-size: 13px; color: #909399; margin-top: 5px; }
            .result-panel { margin-top: 20px; padding: 15px; background: #f0f9eb; border-radius: 4px; color: #67c23a; }
        </style>
    </head>
    <body>
        <div id="app">
            <h2>🚀 ERP 极速抓取接收与推送系统 (全自动版)</h2>
            <div style="margin-bottom: 20px; color: #E6A23C; line-height: 1.6;">
                <p>1. 在 ERP 网页正常操作，网页会自动每30秒执行【查询】并【展开】。</p>
                <p>2. <b>油猴脚本会在展开后自动提取数据并发送到这里累加！系统每 30 秒会自动将所有累计数据推送到小程序！</b></p>
                <p>3. 你可以在任何时候手动点击 <b>【仅导出 Excel】</b> 来获取本地表格。</p>
            </div>
            
            <div class="header-panel">
                <div>
                    <div class="status-text">
                        🤖 后台与计时状态：{{ status.current_action }}
                    </div>
                    <div class="sub-text">
                        上次接收时间：{{ status.last_scrape_time }} | 当前缓存订单数：{{ status.scraped_count }} 条
                    </div>
                </div>
                <div>
                    <el-button type="danger" size="large" @click="handleClear" :disabled="status.scraped_count === 0" style="margin-right: 10px;">
                        🗑️ 清空缓存数据
                    </el-button>
                    <el-button type="success" size="large" @click="handleExport" :loading="exporting" :disabled="status.scraped_count === 0">
                        📊 仅导出 Excel
                    </el-button>
                    <!-- 隐藏了手动推送按钮，因为现在是纯自动推送 -->
                </div>
            </div>

            <div v-if="pushResult" class="result-panel">
                <h4>✅ 最新 {{ pushResult.type || '推送' }} 结果 ({{ pushResult.time }})：</h4>
                <pre style="margin:0; white-space: pre-wrap; word-wrap: break-word;">{{ JSON.stringify(pushResult.result, null, 2) }}</pre>
            </div>

            <h3 style="margin-top: 30px;">已接收数据预览</h3>
            <el-table :data="status.orders" border style="width: 100%" empty-text="等待油猴脚本推送数据...">
                <el-table-column prop="所属平台" label="所属平台" width="100">
                    <template #default="scope">
                        <el-tag type="warning">{{ scope.row['所属平台'] }}</el-tag>
                    </template>
                </el-table-column>
                <el-table-column prop="用户昵称" label="用户昵称" width="120">
                    <template #default="scope">{{ scope.row['用户昵称'] }}</template>
                </el-table-column>
                <el-table-column prop="订单号" label="订单号" width="200">
                    <template #default="scope">{{ scope.row['订单号'] }}</template>
                </el-table-column>
                <el-table-column prop="下单时间" label="下单时间" width="160">
                    <template #default="scope">{{ scope.row['下单时间'] }}</template>
                </el-table-column>
                <el-table-column prop="实付金额" label="实付金额" width="100">
                    <template #default="scope">
                        <span style="color: #F56C6C; font-weight: bold;">{{ scope.row['实付金额'] }}</span>
                    </template>
                </el-table-column>
                <el-table-column prop="产品规格" label="产品规格">
                    <template #default="scope">{{ scope.row['产品规格'] }}</template>
                </el-table-column>
            </el-table>
        </div>

        <script src="https://unpkg.com/vue@3/dist/vue.global.js"></script>
        <script src="https://unpkg.com/element-plus"></script>
        <script>
            const { createApp, ref, onMounted, onUnmounted } = Vue;

            createApp({
                setup() {
                    const status = ref({
                        is_scraping: false,
                        last_scrape_time: '...',
                        scraped_count: 0,
                        current_action: '初始化...',
                        orders: []
                    });
                    const pushing = ref(false);
                    const exporting = ref(false);
                    const pushResult = ref(null);
                    let timer = null;

                    const fetchStatus = async () => {
                        try {
                            const res = await fetch('/api/status');
                            const data = await res.json();
                            status.value = data;
                            if (data.push_result) {
                                pushResult.value = data.push_result;
                            }
                        } catch(e) {
                            console.error("获取状态失败", e);
                        }
                    };

                    const handleExport = async () => {
                        exporting.value = true;
                        try {
                            const res = await fetch('/api/export_excel', { method: 'POST' });
                            const data = await res.json();
                            if(data.code === 200) {
                                ElementPlus.ElMessage.success('导出成功！即将自动下载 Excel...');
                                window.location.href = "/api/download_excel";
                            } else {
                                ElementPlus.ElMessage.error(data.msg || '导出失败');
                            }
                        } catch(e) {
                            ElementPlus.ElMessage.error('网络请求失败');
                        } finally {
                            exporting.value = false;
                        }
                    };

                    const handlePush = async () => {
                        pushing.value = true;
                        try {
                            const res = await fetch('/api/push_orders', { method: 'POST' });
                            const data = await res.json();
                            if(data.code === 200) {
                                ElementPlus.ElMessage.success('手动推送成功！');
                                fetchStatus(); // 刷新结果
                            } else {
                                ElementPlus.ElMessage.error(data.msg || '推送失败');
                            }
                        } catch(e) {
                            ElementPlus.ElMessage.error('网络请求失败');
                        } finally {
                            pushing.value = false;
                        }
                    };

                    const handleClear = async () => {
                        if(confirm('确定要清空已经提取的 ' + status.value.scraped_count + ' 条数据吗？')) {
                            try {
                                const res = await fetch('/api/clear_orders', { method: 'POST' });
                                const data = await res.json();
                                if(data.code === 200) {
                                    ElementPlus.ElMessage.success('清空成功！');
                                    fetchStatus();
                                }
                            } catch(e) {
                                ElementPlus.ElMessage.error('网络请求失败');
                            }
                        }
                    };

                    onMounted(() => {
                        fetchStatus();
                        // 每 2 秒刷新一次页面状态
                        timer = setInterval(fetchStatus, 2000);
                    });

                    onUnmounted(() => {
                        if (timer) clearInterval(timer);
                    });

                    return { status, pushing, exporting, pushResult, handleExport, handlePush, handleClear };
                }
            }).use(ElementPlus).mount('#app');
        </script>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content)

if __name__ == "__main__":
    print("=====================================================")
    print("[*] 正在启动纯净版后台服务...")
    print("[+] 将自动启动专用 Edge/Chrome 窗口，并附加防后台休眠参数。")
    print("[>] 请在浏览器中打开前端监控面板: http://127.0.0.1:8000")
    print("=====================================================")
    if os.environ.get("ERP_AUTO_OPEN_BROWSER", "1") != "0":
        launch_erp_browser_later()
    # 启动 FastAPI 服务，host 和 port 绑定本地
    uvicorn.run(app, host="127.0.0.1", port=8000)
