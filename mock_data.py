import os
import requests
import random
import time
from datetime import datetime, timedelta

# FastAPI 服务地址，请确保服务已启动
API_URL = os.getenv("MOCK_API_URL", "http://127.0.0.1:8000/api/order")

# 鉴权 Token
HEADERS = {
    "Authorization": f"Bearer {os.getenv('ORDER_API_TOKEN', 'dev-token')}",
    "Content-Type": "application/json"
}

# 模拟数据选项
nicknames = ["张三", "李四", "王五", "赵六", "小明", "大华", "静静", "强哥"]
platforms = ["淘宝", "京东", "拼多多", "抖音", "快手", "小红书"]
mobile_prefixes = ["138", "139", "150", "158", "188", "186", "177", "199"]

def generate_random_mobile():
    """生成随机的11位手机号"""
    prefix = random.choice(mobile_prefixes)
    suffix = "".join([str(random.randint(0, 9)) for _ in range(8)])
    return prefix + suffix

def generate_random_order_no():
    """生成随机的订单号 (基于当前时间戳及随机数)"""
    timestamp = int(time.time() * 1000)
    rand_str = f"{random.randint(1000, 9999)}"
    return f"DD{timestamp}{rand_str}"

def generate_random_time():
    """生成过去7天内的随机时间"""
    now = datetime.now()
    days_ago = random.randint(0, 7)
    random_time = now - timedelta(days=days_ago, hours=random.randint(0, 23), minutes=random.randint(0, 59))
    return random_time.strftime("%Y-%m-%d %H:%M:%S")

def generate_and_post_mock_data(count=10):
    """
    生成并发送模拟数据到后端
    """
    print(f"开始生成 {count} 条模拟订单数据并发送到 {API_URL} ...\n")
    
    success_count = 0
    fail_count = 0
    
    for i in range(count):
        # 组装一条订单数据
        order_data = {
            "nickname": random.choice(nicknames) + str(random.randint(1, 99)),
            "order_no": generate_random_order_no(),
            "platform": random.choice(platforms),
            "create_time": generate_random_time(),
            "mobile": generate_random_mobile()
        }
        
        try:
            # 发送 POST 请求到后端
            response = requests.post(API_URL, json=order_data, headers=HEADERS)
            result = response.json()
            
            if response.status_code == 200 and result.get("code") == 200:
                print(f"[成功] 第 {i+1} 条: 订单号 {order_data['order_no']} -> {result['msg']}")
                success_count += 1
            else:
                print(f"[失败] 第 {i+1} 条: 返回状态码 {response.status_code}, 内容 {response.text}")
                fail_count += 1
                
        except Exception as e:
            print(f"[异常] 第 {i+1} 条: 请求发生错误 - {str(e)}")
            fail_count += 1
            
        # 短暂休眠，避免请求过快导致订单号重复
        time.sleep(0.1)
        
    print(f"\n模拟数据插入完成！成功 {success_count} 条，失败 {fail_count} 条。")
    print("您可以现在刷新前端页面 (index.html) 并在浏览器查看最新数据。")

if __name__ == "__main__":
    # 调用函数，默认生成 20 条模拟数据
    generate_and_post_mock_data(20)
