import os
import time
import re
import pandas as pd
from datetime import datetime
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

ERP_URL = os.getenv("ERP_URL", "https://erp.example.com")
ERP_USERNAME = os.getenv("ERP_USERNAME", "")
ERP_PASSWORD = os.getenv("ERP_PASSWORD", "")
ERP_SHOP_NAME = os.getenv("ERP_SHOP_NAME", "")

def clean_phone(phone_str):
    if not phone_str:
        return ""
    # 去除空格和横杠
    return re.sub(r'[\s\-]', '', str(phone_str))

def extract_platform(text):
    """根据文本智能识别所属平台"""
    text_upper = text.upper()
    if "淘宝" in text or "TAOBAO" in text_upper: return "淘宝"
    if "拼多多" in text or "PDD" in text_upper: return "拼多多"
    if "快手" in text or "KUAISHOU" in text_upper: return "快手"
    if "抖音" in text or "DOUYIN" in text_upper: return "抖音"
    if "小红书" in text or "RED" in text_upper: return "小红书"
    if "京东" in text or "JD" in text_upper: return "京东"
    return "淘宝" # 默认淘宝 (百花秘源)

def main():
    print("====== 🚀 快递助手ERP 自动抓取脚本 ======")
    
    with sync_playwright() as p:
        # headless=False 让我们能看到浏览器的操作界面，方便调试和在异常时手动接管
        browser = p.chromium.launch(headless=False, args=['--start-maximized'])
        context = browser.new_context(no_viewport=True)
        page = context.new_page()

        # 1. 自动登录
        print("[*] 正在打开 ERP 登录页...")
        page.goto(ERP_URL)
        
        print("[*] 正在自动填写账号密码...")
        # 匹配常见的输入框
        if not ERP_USERNAME or not ERP_PASSWORD:
            raise RuntimeError("Missing ERP_USERNAME or ERP_PASSWORD environment variables.")
        page.locator('input[type="text"]').first.fill(ERP_USERNAME)
        page.locator('input[type="password"]').first.fill(ERP_PASSWORD)
        
        # 点击登录按钮
        page.locator('button:has-text("登录")').first.click()

        print("[*] 等待系统加载进入首页...")
        page.wait_for_timeout(3000)
        page.wait_for_load_state("networkidle")

        # 2. 跳转订单列表
        print("[*] 准备进入【订单列表】...")
        print("[!] 提示：如果程序没有自动点进订单列表，请你在浏览器里【手动点击】一下，程序会继续等待！")
        
        try:
            # 尝试点击左侧菜单 (根据常见 ERP 命名)
            menu_item = page.locator('text="订单管理"').first
            if menu_item.is_visible(timeout=3000):
                menu_item.click()
                page.wait_for_timeout(1000)
            page.locator('text="订单列表"').first.click()
        except Exception:
            pass # 允许用户手动点击

        # 等待页面出现“展开”字样，说明订单列表已经加载出来了
        try:
            # 等待长达 20 秒，给你充足的时间手动点进订单列表
            page.wait_for_selector('text="展开"', timeout=20000)
            print("[+] 成功进入订单列表页！")
        except PlaywrightTimeoutError:
            print("[-] ⚠️ 没检测到订单列表里的“展开”按钮，请确认已进入页面并且有数据！给你 10 秒钟手动调整...")
            page.wait_for_timeout(10000)

        # 3. 自动筛选店铺 (目前测试：百花秘源)
        print(f"[*] 正在尝试筛选店铺：{ERP_SHOP_NAME or '未配置，跳过自动筛选'} ...")
        try:
            shop_input = page.locator('input[placeholder*="店铺"], input[placeholder*="网店"]')
            if shop_input.count() > 0:
                if not ERP_SHOP_NAME:
                    raise RuntimeError("ERP_SHOP_NAME is empty.")
                shop_input.first.fill(ERP_SHOP_NAME)
                page.wait_for_timeout(1000)
                page.keyboard.press("Enter")
                
                # 点击查询按钮
                search_btn = page.locator('button:has-text("查询"), button:has-text("搜索")').first
                if search_btn.count() > 0:
                    search_btn.click()
                print("[+] 已触发店铺筛选，等待数据刷新...")
                page.wait_for_timeout(3000)
            else:
                print("[-] ⚠️ 未找到自动筛选框，请在浏览器里手动筛选目标店铺，给你 15 秒钟...")
                page.wait_for_timeout(15000)
        except Exception as e:
            print(f"[-] 筛选店铺时出错，请手动筛选...")
            page.wait_for_timeout(15000)

        # 4. 核心逻辑：点击展开并实时抓取
        print("[*] ⬇️ 开始执行【展开并抓取】逻辑...")
        scraped_orders = []
        
        # 获取当前页所有的“展开”按钮
        expand_buttons = page.locator('text="展开"')
        count = expand_buttons.count()
        print(f"[*] 当前页面发现 {count} 个订单，开始依次抓取！")

        for i in range(count):
            print(f"\n>>> 正在处理第 {i+1}/{count} 个订单...")
            btn = expand_buttons.nth(i)
            
            # 点击展开
            try:
                btn.scroll_into_view_if_needed()
                btn.click()
                # 必须等待一小会儿，让面板的 DOM 渲染出来，数据才能展示
                page.wait_for_timeout(1500) 
            except Exception as e:
                print(f"[-] 点击展开失败，跳过: {e}")
                continue

            # 抓取数据
            # 由于不确定快递助手具体的嵌套层级，我们用最暴力的【局部纯文本 + 正则】提取法
            # 这种方法即使他们前端改了 HTML 标签或 Class 名字也依然有效！
            try:
                # 寻找包含该按钮的最近一个可能包含完整订单信息的容器 (通常向上找几层就是整个 Row)
                # 如果 xpath 找不到，就直接获取整个 body 的纯文本作为兜底
                container = btn.locator("xpath=../../../../..")
                text_content = ""
                
                try:
                    text_content = container.inner_text()
                except:
                    pass
                    
                if len(text_content) < 50:
                    # 如果局部获取失败，直接把当前页面的所有文字拿下来进行正则匹配
                    text_content = page.inner_text("body")
                
                # ------ 正则提取核心字段 ------
                # 1. 订单号: 匹配“订单号：”或“订单编号：”后面的字母数字
                order_sn_match = re.search(r'(?:订单号|订单编号|平台单号)[:：\s]*([A-Za-z0-9_-]+)', text_content)
                order_sn = order_sn_match.group(1) if order_sn_match else f"UNKNOWN_{int(time.time())}_{i}"
                
                # 2. 手机号: 匹配中国大陆手机号规则
                phone_match = re.search(r'1[3-9](?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d(?:\s|-)*\d', text_content)
                phone = clean_phone(phone_match.group()) if phone_match else ""
                
                # 3. 用户昵称: 匹配买家昵称
                nickname_match = re.search(r'(?:买家昵称|用户昵称|买家ID|收件人)[:：\s]*([^\n\r\t]+)', text_content)
                nickname = nickname_match.group(1).strip() if nickname_match else "未知昵称"
                
                # 4. 下单时间
                time_match = re.search(r'(?:下单时间|创建时间|交易时间|付款时间)[:：\s]*(\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2})', text_content)
                create_at = time_match.group(1) if time_match else datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                
                # 5. 所属平台
                platform = extract_platform(text_content)

                order_data = {
                    "用户昵称": nickname,
                    "订单号": order_sn,
                    "所属平台": platform,
                    "下单时间": create_at,
                    "手机号": phone
                }
                scraped_orders.append(order_data)
                print(f"[+] 抓取成功: 单号={order_sn} | 手机={phone} | 平台={platform}")
                
            except Exception as e:
                print(f"[-] 解析数据失败: {e}")
            
            # 收起面板，防止页面因为展开太多导致卡顿 (点击“收起”)
            try:
                collapse_btn = page.locator('text="收起"').first
                if collapse_btn.is_visible():
                    collapse_btn.click()
                    page.wait_for_timeout(500)
            except:
                pass

        # 5. 自动生成待推送的 Excel
        print("\n====== 抓取结束 ======")
        if scraped_orders:
            df = pd.DataFrame(scraped_orders)
            # 确保列名严格符合之前 push_to_miniprogram.py 的要求
            columns = ["用户昵称", "订单号", "所属平台", "下单时间", "手机号"]
            # 过滤掉缺失字段的键，并按顺序排列
            df = df.reindex(columns=columns)
            
            excel_path = "待推送订单.xlsx"
            df.to_excel(excel_path, index=False)
            print(f"[+] 🎉 成功将 {len(scraped_orders)} 条真实订单保存到了当前目录的 '{excel_path}' 中！")
            print("[+] 现在你可以直接运行 `python push_to_miniprogram.py` 将它们推送到小程序了！")
        else:
            print("[-] ⚠️ 没能在页面上解析出任何订单数据，请检查网页内容或正则。")

        browser.close()

if __name__ == "__main__":
    main()
