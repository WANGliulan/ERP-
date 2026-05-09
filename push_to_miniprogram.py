import os
import sys
import json
import hashlib
import urllib.parse
import requests
import pandas as pd
import time
from datetime import datetime

# ================= 配置区 =================
# 1. 小程序接口配置
API_URL = os.getenv("MINIPROGRAM_API_URL", "https://example.com/api/sendOrder")
SECRET_KEY = os.getenv("MINIPROGRAM_SECRET_KEY", "")

# 2. 频率控制配置 (由于客户限制每分钟单IP一次，为保险起见，我们设置每次请求之间间隔65秒)
# 并且建议每次最多推多少条数据（这里默认把全部数据一次性作为数组传过去，因为我们是一次请求传多个订单）
# 如果一次推太多会被截断，请跟客户确认单次请求最大的订单数量。目前假设一次请求能传所有。
WAIT_SECONDS_BETWEEN_REQUESTS = 65 

# 3. 文件路径配置
# 你可以把这里改成你实际的 Excel 文件路径
EXCEL_FILE_PATH = os.getenv("PENDING_EXCEL_PATH", "./待推送订单.xlsx")
# 用于记录已经成功推送过的订单号，避免重复推送
PUSHED_RECORDS_FILE = os.getenv("PUSHED_RECORDS_FILE", "./pushed_orders.txt")

# ================= 辅助函数 =================

def load_pushed_records():
    """读取已推送的订单记录，返回一个集合"""
    if not os.path.exists(PUSHED_RECORDS_FILE):
        return set()
    with open(PUSHED_RECORDS_FILE, 'r', encoding='utf-8') as f:
        return set(line.strip() for line in f if line.strip())

def save_pushed_records(order_sns):
    """追加保存新成功推送的订单号"""
    with open(PUSHED_RECORDS_FILE, 'a', encoding='utf-8') as f:
        for sn in order_sns:
            f.write(f"{sn}\n")

def generate_test_excel():
    """生成测试用的 Excel 模板，如果文件不存在的话"""
    if os.path.exists(EXCEL_FILE_PATH):
        return
    print(f"[*] 未找到指定的 Excel 文件 '{EXCEL_FILE_PATH}'，正在自动生成测试模板...")
    test_data = [
        {"用户昵称": "张三测试", "订单号": f"TEST{int(datetime.now().timestamp())}01", "所属平台": "抖音", "下单时间": "2026-03-21 10:00:00", "手机号": "13800138000"},
        {"用户昵称": "李四测试", "订单号": f"TEST{int(datetime.now().timestamp())}02", "所属平台": "快手", "下单时间": "2026-03-21 10:05:00", "手机号": "13900139000"},
        {"用户昵称": "王五测试", "订单号": f"TEST{int(datetime.now().timestamp())}03", "所属平台": "小红书", "下单时间": "2026-03-21 10:10:00", "手机号": "15000150000"}
    ]
    df = pd.DataFrame(test_data)
    try:
        df.to_excel(EXCEL_FILE_PATH, index=False)
        print(f"[+] 测试模板 '{EXCEL_FILE_PATH}' 生成成功！\n")
    except Exception as e:
        print(f"[-] 生成测试模板失败: {e}")
        sys.exit(1)

    # ================= 核心推送逻辑 =================
    
    # 既然对方说“如果是 JSON 我还要处理逻辑”，言下之意是他期望我们传纯纯的 formdata 嵌套数组结构！
    # 也就是：
    # orders[0][order_sn]=TEST1
    # orders[0][nickname]=张三
    # orders[1][order_sn]=TEST2
    # 等等... 这种格式在 PHP 里接收后，直接就是一个完美的多维数组，他不需要做任何 json_decode 处理。
    
    orders_data_for_form = []

def main():
    print("====== 开始执行订单推送任务 ======")
    
    # 1. 确保有测试 Excel（如果没有则自动生成）
    generate_test_excel()

    # 2. 读取 Excel 数据
    print(f"[*] 正在读取 Excel 文件: {EXCEL_FILE_PATH}")
    try:
        df = pd.read_excel(EXCEL_FILE_PATH, dtype=str) # 全部作为字符串读取，避免手机号和订单号变形
        # 去除全表的 NaN (空值) 为空字符串
        df = df.fillna('')
    except Exception as e:
        print(f"[-] 读取 Excel 失败！请检查文件是否存在且未被占用。错误信息: {e}")
        return

    # 检查表头是否符合要求
    required_columns = ["用户昵称", "订单号", "所属平台", "下单时间", "手机号"]
    for col in required_columns:
        if col not in df.columns:
            print(f"[-] Excel 格式错误！缺少必须的表头: {col}")
            return
            
    # 3. 加载已经推送过的订单号（本地去重）
    pushed_set = load_pushed_records()
    print(f"[*] 本地已记录 {len(pushed_set)} 条推送成功的订单。")

    # 4. 构建推送数据
    orders_to_push = []
    order_sns_in_this_batch = []
    
    for index, row in df.iterrows():
        order_sn = str(row.get("订单号", "")).strip()
        
        # 去重判断
        if not order_sn or order_sn in pushed_set:
            continue
            
        # 如果老板的示例是：["\"order_sn\"=>\"abc1\",\"price\"=>100,..."]
        # 注意：这里的 `=>` 和双引号转义说明，它其实是直接传递了一个包含 JSON 格式对象的字符串，或者说后端做了一个比较奇怪的编码。
        # 最可能的情况是：orders[] 的值是一个标准的 JSON 字符串 `{"order_sn":"abc1","price":100...}`
        # 但是示例 `["\"order_sn\"=>\"abc1\",..."]` 可能是某一种语言（比如 PHP 的 print_r）打印出来的内部表示，而不是真的需要发这个怪异的字符串！
        # 但我们先严格按照 `json_encode(orders)` 后的字符串拼接试试。
        
        # 组装单个订单字典 (按照接口要求的字段名)
        order_dict = {
            "order_sn": order_sn,
            "nickname": str(row.get("用户昵称", "")).strip(),
            "phone": str(row.get("手机号", "")).strip(),
            "create_at": str(row.get("下单时间", "")).strip(),
            "order_source": str(row.get("所属平台", "")).strip()
        }
        
        # 我们回退到最初标准的 JSON 构建方式，但需要注意发送给签名的可能是 `\u` 转义的。
        # 这里尝试原生的无空格、保留 unicode 转义的 JSON:
        # 客户最终确认：orders 是一个数组，每个元素是一个 JSON 字符串
        print(f"DEBUG: 正在处理订单号: {order_sn}")
        json_str = json.dumps(order_dict, ensure_ascii=False, separators=(',', ':'))
        orders_to_push.append(json_str)
        order_sns_in_this_batch.append(order_sn)

    total_valid = len(orders_to_push)
    if total_valid == 0:
        print("[*] 没有需要推送的新订单（可能全部都是重复或空订单）。任务结束。")
        return

    print(f"[*] 本次筛选出 {total_valid} 条待推送新订单。")

    # ================= 批处理发送逻辑 =================
    # 根据客户要求：限制了每分钟单ip一次。
    # 为了避免单次传过多的订单导致 Nginx 报 413 Payload Too Large 或者超时，
    # 我们采用分批发送的机制。假设一次发送 200 条，每发完一次等待 65 秒。
    # （如果你的总数据量一般很小，那其实就是一次性全发过去了）
    BATCH_SIZE = 200 
    
    # 拆分批次
    batches = [orders_to_push[i:i + BATCH_SIZE] for i in range(0, total_valid, BATCH_SIZE)]
    batch_sns = [order_sns_in_this_batch[i:i + BATCH_SIZE] for i in range(0, total_valid, BATCH_SIZE)]
    
    print(f"[*] 将拆分为 {len(batches)} 个批次进行推送，每批最多 {BATCH_SIZE} 条。为了避免触发 IP 限制，每次推送后将等待 {WAIT_SECONDS_BETWEEN_REQUESTS} 秒。")

    total_success_count = 0
    total_fail_count = 0

    for batch_index, (current_batch, current_sns) in enumerate(zip(batches, batch_sns)):
        print(f"\n>>> 正在推送第 {batch_index + 1}/{len(batches)} 批次 (共 {len(current_batch)} 条订单)...")
        
        # 5. 生成 Sign 签名
        import urllib.parse
        parts = []
        for i, json_str in enumerate(current_batch):
            key_encoded = urllib.parse.quote(f"orders[{i}]")
            val_encoded = urllib.parse.quote_plus(json_str)
            parts.append(f"{key_encoded}={val_encoded}")
            
        query_string = "&".join(parts)
        sign_raw_str = query_string + SECRET_KEY
        sign = hashlib.md5(sign_raw_str.encode('utf-8')).hexdigest().lower()

        # 6. 构造 multipart/form-data 请求体
        files = [
            ('sign', (None, sign))
        ]
        for json_str in current_batch:
            files.append(('orders[]', (None, json_str)))

        try:
            response = requests.post(API_URL, files=files, timeout=30)
            try:
                res_data = response.json()
            except ValueError:
                res_data = response.text
                
            is_success = False
            if isinstance(res_data, dict):
                status = res_data.get('status')
                code = res_data.get('code')
                if status == 1 or code == 200 or str(status) == '1':
                    is_success = True
                elif status == 0 or 'error' in res_data:
                    is_success = False
                else:
                    is_success = True
            elif response.status_code == 200:
                is_success = True

            if response.status_code == 200 and is_success:
                print(f"[+] 推送请求成功！接口返回: {res_data}")
                save_pushed_records(current_sns)
                total_success_count += len(current_batch)
            else:
                print(f"[-] 推送失败！接口返回异常或业务报错。")
                print(f"[-] HTTP状态码: {response.status_code} | 返回内容: {res_data}")
                total_fail_count += len(current_batch)

        except requests.exceptions.Timeout:
            print("[-] 推送失败：接口调用超时！")
            total_fail_count += len(current_batch)
        except requests.exceptions.RequestException as e:
            print(f"[-] 推送失败：网络请求发生错误！详情: {e}")
            total_fail_count += len(current_batch)

        # 7. 频率控制等待 (如果是最后一批，就不用等了)
        if batch_index < len(batches) - 1:
            print(f"[*] ⏳ 为了防止触发单IP每分钟一次的限制，脚本将暂停等待 {WAIT_SECONDS_BETWEEN_REQUESTS} 秒...")
            for remaining in range(WAIT_SECONDS_BETWEEN_REQUESTS, 0, -1):
                # 倒计时显示
                sys.stdout.write(f"\r还需等待 {remaining:2d} 秒 ")
                sys.stdout.flush()
                time.sleep(1)
            print("\r继续执行下一批次推送...        ")

    # 全部跑完后的最终统计
    print(f"\n====== 最终推送统计 ======")
    print(f"总计成功推送: {total_success_count} 条")
    print(f"总计失败推送: {total_fail_count} 条")
    print(f"成功订单号已记录到 {PUSHED_RECORDS_FILE} 中，下次运行自动跳过。")

if __name__ == "__main__":
    main()
