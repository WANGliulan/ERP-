// ==UserScript==
// @name         ERP订单抓取并上传 - 全自动 v5.12
// @namespace    http://tampermonkey.net/
// @version      5.12
// @description  自动查询+展开+提取6字段并上传后台，支持自动翻页、平台徽章识别、后台去重增量推送
// @author       GPT
// @match        https://erp.kuaidizs.cn/*
// @match        http://erp.kuaidizs.cn/*
// @match        https://erp1.kuaidizs.cn/*
// @match        http://erp1.kuaidizs.cn/*
// @match        https://erp2.kuaidizs.cn/*
// @match        http://erp2.kuaidizs.cn/*
// @match        https://erp3.kuaidizs.cn/*
// @match        http://erp3.kuaidizs.cn/*
// @run-at       document-end
// @grant        GM_xmlhttpRequest
// @grant        GM_addStyle
// @connect      127.0.0.1
// @connect      localhost
// ==/UserScript==

(function () {
    'use strict';

    const API_BASE = 'http://127.0.0.1:8000/api';
    const POLL_INTERVAL = 2000; // 与后台轮询间隔
    const AFTER_EXPAND_WAIT = 3000;
    const AFTER_QUERY_WAIT = 3000;
    const AFTER_PAGE_WAIT = 2500;

    let isAutoRunning = false;
    let lastCommandId = null;

    const sleep = (ms) => new Promise(res => setTimeout(res, ms));
    const log = (...args) => console.log('[ERP-AUTO]', ...args);

    function smartClick(el) {
        if (!el) return false;
        try {
            el.scrollIntoView?.({ block: 'center', inline: 'center', behavior: 'auto' });
            el.focus?.({ preventScroll: true });
            const rect = el.getBoundingClientRect?.();
            const eventInit = {
                bubbles: true,
                cancelable: true,
                view: window,
                clientX: rect ? rect.left + rect.width / 2 : 0,
                clientY: rect ? rect.top + rect.height / 2 : 0
            };
            ['pointerdown', 'mousedown', 'pointerup', 'mouseup', 'click'].forEach(type => {
                const EventCtor = type.startsWith('pointer') && window.PointerEvent ? PointerEvent : MouseEvent;
                el.dispatchEvent(new EventCtor(type, eventInit));
            });
            return true;
        } catch (err) {
            try {
                el.click();
                return true;
            } catch (clickErr) {
                console.error('点击失败', err, clickErr);
                return false;
            }
        }
    }

    function gmRequest(method, url, data) {
        return new Promise((resolve, reject) => {
            GM_xmlhttpRequest({
                method,
                url,
                headers: { 'Content-Type': 'application/json' },
                data: data ? JSON.stringify(data) : undefined,
                timeout: 15000,
                onload: (res) => {
                    try {
                        resolve(res.responseText ? JSON.parse(res.responseText) : {});
                    } catch {
                        resolve({ raw: res.responseText });
                    }
                },
                ontimeout: () => reject(new Error('请求后台超时')),
                onerror: (err) => reject(err)
            });
        });
    }

    const getBackendCommand = () => gmRequest('GET', `${API_BASE}/get_command`);

    function ackBackendCommand(commandId, status, message = '') {
        if (!commandId) return Promise.resolve();
        return gmRequest('POST', `${API_BASE}/command_ack`, { command_id: commandId, status, message })
            .catch(err => console.error('命令确认失败', err));
    }

    GM_addStyle(`
      .erp-helper-btn {
        position: fixed;
        right: 16px;
        z-index: 999999;
        padding: 10px 14px;
        color: #fff;
        border-radius: 6px;
        cursor: pointer;
        box-shadow: 0 2px 8px rgba(0,0,0,0.2);
        font-size: 14px;
      }
      #erp-auto-run { top: 140px; background: #409EFF; }
      #erp-manual-run { top: 190px; background: #67C23A; }
      #erp-status { top: 240px; background: #E6A23C; min-width: 180px; text-align: center; }
    `);

    function createButtons() {
        if (document.getElementById('erp-auto-run')) return;
        const autoBtn = document.createElement('div');
        autoBtn.id = 'erp-auto-run';
        autoBtn.className = 'erp-helper-btn';
        autoBtn.innerText = '⏩ 立即查询+展开+翻页上传';
        autoBtn.onclick = () => executeAutoTaskFlow();
        document.body.appendChild(autoBtn);

        const manualBtn = document.createElement('div');
        manualBtn.id = 'erp-manual-run';
        manualBtn.className = 'erp-helper-btn';
        manualBtn.innerText = '🚀 手动补抓本页并发送后台';
        manualBtn.onclick = () => extractAndUpload(false);
        document.body.appendChild(manualBtn);

        const status = document.createElement('div');
        status.id = 'erp-status';
        status.className = 'erp-helper-btn';
        status.innerText = '就绪';
        document.body.appendChild(status);
    }

    function updateBtnStatus(text, color) {
        const status = document.getElementById('erp-status');
        if (status) {
            status.innerText = text;
            if (color) status.style.background = color;
        }
    }

    function clickQueryButton() {
        // 1) 明确选择器：kdzs-search-btn 或 ant primary submit
        const explicit =
            document.querySelector('button.kdzs-search-btn') ||
            document.querySelector('button.ant-btn-primary[type="submit"]');
        if (explicit && explicit.offsetParent !== null) { smartClick(explicit); return explicit; }

        // 2) 文案含“查询”的可见元素（按钮/span）
        const candidates = [...document.querySelectorAll('button, span, div, a')];
        const target = candidates.find(el => {
            const txt = (el.innerText || '').replace(/\s+/g, '').trim();
            if (!txt) return false;
            if (!el.offsetParent) return false;
            return txt.includes('查询');
        });
        if (target) { smartClick(target); return target; }

        // 3) 兜底：任意 submit/button
        const fallback = document.querySelector('button[type="submit"], button[type="button"]');
        if (fallback && fallback.offsetParent !== null) { smartClick(fallback); return fallback; }
        return null;
    }

    // 左选昨天，右选今天；若只有一组日期则点“今天+确定”兜底
    async function setDateRangeToToday() {
        const dateInputs = document.querySelectorAll('input[placeholder*="日期"], input[placeholder*="时间"]');
        if (dateInputs.length >= 2) {
            smartClick(dateInputs[0]);
            await sleep(300);
            const y = [...document.querySelectorAll('.el-picker-panel__shortcut, button, span')]
                .find(el => el.innerText && el.innerText.trim() === '昨天');
            smartClick(y);

            smartClick(dateInputs[1]);
            await sleep(300);
            const t = [...document.querySelectorAll('.el-picker-panel__shortcut, button, span')]
                .find(el => el.innerText && el.innerText.trim() === '今天');
            smartClick(t);
        } else if (dateInputs.length === 1) {
            smartClick(dateInputs[0]);
            await sleep(350);
            const todayBtn = [...document.querySelectorAll('.el-picker-panel__shortcut, button, span')]
                .find(el => el.innerText && el.innerText.trim() === '今天');
            smartClick(todayBtn);
            const okBtn = [...document.querySelectorAll('button')].find(el => (el.innerText || '').trim() === '确定');
            smartClick(okBtn);
        }
    }

    function clickAllExpands() {
        const seen = new Set();
        const clickables = [];

        // 1) 常见容器
        const nodes = [...document.querySelectorAll('button, a, span, div')];
        nodes.forEach(el => {
            const txt = (el.innerText || '').replace(/\s+/g, '').trim();
            if (!txt) return;
            if (!txt.includes('展开')) return;
            // 找到最接近的可点击父节点（按钮或带点击事件的元素）
            let target = el;
            for (let i = 0; i < 3 && target; i++) {
                if (target.tagName === 'BUTTON' || typeof target.onclick === 'function' || target.getAttribute('role') === 'button') break;
                target = target.parentElement;
            }
            if (!target) target = el;
            if (!target.offsetParent) return; // 隐藏的不点
            if (seen.has(target)) return;
            seen.add(target);
            clickables.push(target);
        });

        // 2) 类名兜底（如有 expand 关键词）
        const classExpand = [...document.querySelectorAll('[class*="expand"], [data-expand]')].filter(el => el.offsetParent);
        classExpand.forEach(el => { if (!seen.has(el)) { seen.add(el); clickables.push(el); } });

        clickables.forEach(btn => smartClick(btn));
        log(`点击展开按钮 ${clickables.length} 个`);
        return clickables.length;
    }

    function clickAllCollapses() {
        const seen = new Set();
        const clickables = [];
        const nodes = [...document.querySelectorAll('button, a, span, div')];

        nodes.forEach(el => {
            const txt = (el.innerText || '').replace(/\s+/g, '').trim();
            if (!txt || !txt.includes('收起')) return;

            let target = el;
            for (let i = 0; i < 3 && target; i++) {
                if (target.tagName === 'BUTTON' || typeof target.onclick === 'function' || target.getAttribute('role') === 'button') break;
                target = target.parentElement;
            }
            if (!target) target = el;
            if (!target.offsetParent) return;
            if (seen.has(target)) return;
            seen.add(target);
            clickables.push(target);
        });

        clickables.forEach(btn => smartClick(btn));
        log(`点击收起按钮 ${clickables.length} 个`);
        return clickables.length;
    }

    function clickNextPage() {
        const btn = [...document.querySelectorAll('button, a, span, div')].find(el => {
            const txt = (el.innerText || '').trim();
            if (txt !== '下一页' && !txt.includes('下一页')) return false;
            const disabled = el.getAttribute('disabled') !== null || el.classList.contains('is-disabled') || el.classList.contains('disabled');
            return !disabled;
        });
        if (btn) {
            smartClick(btn);
            log('已点击下一页');
            return true;
        }
        log('没有下一页或已是最后一页');
        return false;
    }

    function getPlatformText() {
        let platform = '淘宝/天猫';
        const input = document.querySelector('input[placeholder="选择平台"]');
        if (input && input.value.trim()) platform = input.value.trim();
        if (platform === '淘宝/天猫') {
            const tag = document.querySelector('.el-select__tags .el-tag__content');
            if (tag && tag.innerText.trim()) platform = tag.innerText.trim();
        }
        if (platform === '淘宝/天猫') {
            const select = [...document.querySelectorAll('div, span, label')].find(el => {
                const txt = (el.innerText || '').trim();
                return txt.includes('所属平台') || txt.includes('平台');
            });
            if (select) {
                const val = (select.innerText || '').replace(/所属平台|平台|：|:/g, '').trim();
                if (val) platform = val;
            }
        }
        return platform;
    }

    const PLATFORM_CHARS = ['抖','淘','红','视','其','拼','京','快']; // 常见平台单字

    const normalizePlatform = (val, fallback = '未知') => {
        if (PLATFORM_CHARS.includes((val || '').trim())) return (val || '').trim();
        if (PLATFORM_CHARS.includes((fallback || '').trim())) return (fallback || '').trim();
        return '未知';
    };

    // 优先取店铺徽章：仅识别常见平台单字，限定在订单容器及其祖先内
    function detectPlatformFromBadge(container, fallback, nicknameHint = '') {
        const isAllowed = (txt) => PLATFORM_CHARS.includes((txt || '').trim());

        const findBadgeIn = (root) => {
            if (!root) return null;
            // 优先 class 含 r-trade-
            const trade = [...root.querySelectorAll('span')].find(el => {
                const cls = el.className || '';
                if (!/r-trade-/.test(cls)) return false;
                if (!el.offsetParent) return false;
                const txt = (el.innerText || '').trim();
                return isAllowed(txt);
            });
            if (trade) return trade.innerText.trim();

            // 退而求其次：任意可见元素且文本是白名单单字
            const any = [...root.querySelectorAll('span, i, b, em, strong, div')].find(el => {
                if (!el.offsetParent) return false;
                const txt = (el.innerText || '').trim();
                return isAllowed(txt);
            });
            return any ? any.innerText.trim() : null;
        };

        // 0) 当前容器内找徽章
        let found = findBadgeIn(container);
        if (found) return found;

        // 1) 向上扩 5 层，在祖先中找徽章（列表行和订单详情常见结构）
        let parent = container.parentElement;
        for (let d = 0; d < 5 && parent; d++) {
            found = findBadgeIn(parent);
            if (found) return found;
            parent = parent.parentElement;
        }

        // 2) 在昵称锚点附近找白名单单字
        const nicknameAnchor = [...container.querySelectorAll('span, div, b, strong, em, button, a')]
            .find(el => {
                const txt = (el.innerText || '').trim();
                return txt.includes('昵称') || txt.includes('买家昵称') || txt.includes('复制昵称');
            });

        const scanAround = (el) => {
            if (!el) return null;
            let current = el;
            for (let depth = 0; depth < 8 && current; depth++) {
                let sib = current.previousElementSibling;
                while (sib) {
                    const txt = (sib.innerText || '').trim();
                    if (isAllowed(txt)) return txt;
                    sib = sib.previousElementSibling;
                }
                current = current.parentElement;
            }
            return null;
        };

        found = scanAround(nicknameAnchor);
        if (found) return found;

        // 3) 用已提取昵称文本作为锚点再找一次
        if (nicknameHint) {
            const nameNodes = [...container.querySelectorAll('*')].filter(el => {
                const txt = (el.innerText || '').trim();
                return txt && txt.includes(nicknameHint);
            });
            for (const node of nameNodes) {
                found = scanAround(node);
                if (found) return found;
            }
        }

        // 4) 仍未找到，回退（会在 normalizePlatform 过滤为白名单/未知）
        return normalizePlatform(fallback, fallback);
    }

    // 更稳定的容器识别：先按“订单编号”文本做锚点，再向上回溯
    function collectOrderContainers() {
        const treeWalker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT, null, false);
        const orderNodes = [];
        let node;
        while (node = treeWalker.nextNode()) {
            if (node.nodeValue.includes("订单编号：") || node.nodeValue.includes("订单编号:")) {
                orderNodes.push(node);
            }
        }
        if (orderNodes.length === 0) return [];

        const containers = [];
        for (let tNode of orderNodes) {
            let container = tNode.parentElement;
            let steps = 0;
            let found = false;
            while (container.parentElement && steps < 12) {
                container = container.parentElement;
                const text = container.innerText;
                const matchCount = (text.match(/订单编号[：:]/g) || []).length;
                if (matchCount === 1 && (text.includes("付款时间") || text.includes("收件人") || text.includes("规格"))) {
                    containers.push(container);
                    found = true;
                    break;
                }
                steps++;
            }
            if (!found && tNode.parentElement && tNode.parentElement.parentElement) {
                containers.push(tNode.parentElement.parentElement.parentElement);
            }
        }
        return [...new Set(containers)];
    }

    function extractOrders() {
        const cards = collectOrderContainers();
        const result = [];
        cards.forEach((card, idx) => {
            const text = (card.innerText || '').replace(/\s+/g, ' ').trim();

            const orderSnMatch = text.match(/订单编号[：:\s]*([0-9A-Za-z-]+)/);
            const orderSn = orderSnMatch ? orderSnMatch[1] : '';

            const timeMatch = text.match(/\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}/) || text.match(/付款时间[：:]\s*([\d-]+\s[\d:]+)/);
            const orderTime = timeMatch ? (timeMatch[1] || timeMatch[0]) : '';

            const payMatch = text.match(/实付[：:\s]*([0-9]+(?:\.[0-9]+)?)/);
            const pay = payMatch ? payMatch[1] : '';

            const specMatch = text.match(/(规格名称|规格)[：:\s]*([^，,；;]+)/);
            const spec = specMatch ? specMatch[2].trim() : '';

            let nickname = '';
            const nickMatch = text.match(/(买家?昵称|昵称)[：:\s]*([^，,；;]{1,30})/);
            if (nickMatch) {
                nickname = nickMatch[2].trim();
            } else {
                const copyBtn = [...card.querySelectorAll('button, span, a, div')].find(el => (el.innerText || '').includes('复制昵称'));
                if (copyBtn && copyBtn.parentElement) {
                    nickname = (copyBtn.parentElement.innerText || '').replace(/复制昵称/g, '').trim();
                }
            }

            const platformRaw = detectPlatformFromBadge(card, getPlatformText(), nickname);
            const platform = normalizePlatform(platformRaw, getPlatformText());

            if (orderSn) {
                result.push({
                    '所属平台': platform || '未知',
                    '用户昵称': nickname || '',
                    '订单号': orderSn,
                    '下单时间': orderTime || '',
                    '产品规格': spec || '',
                    '实付金额': pay || ''
                });
            } else {
                log(`第 ${idx + 1} 个容器未识别到订单号，已跳过`);
            }
        });
        log(`提取到 ${result.length} 条订单`);
        return result;
    }

    function uploadOrders(orders) {
        if (!orders || !orders.length) {
            log('本页无可上传订单');
            return Promise.resolve();
        }
        return new Promise((resolve) => {
            GM_xmlhttpRequest({
                method: 'POST',
                url: `${API_BASE}/upload_orders`,
                headers: { 'Content-Type': 'application/json' },
                data: JSON.stringify({ orders }),
                onload: (res) => {
                    log('上传完成', res.status, res.responseText);
                    resolve();
                },
                onerror: (err) => {
                    console.error('上传失败', err);
                    resolve();
                }
            });
        });
    }

    async function extractAndUpload(autoMode = false) {
        let page = 1;
        while (true) {
            if (autoMode) {
                updateBtnStatus(`自动展开 - 第${page}页`, '#E6A23C');
                const expandCount = clickAllExpands();
                if (expandCount > 0) await sleep(AFTER_EXPAND_WAIT);
            }

            updateBtnStatus(`提取并上传 - 第${page}页`, '#409EFF');
            const orders = extractOrders();
            await uploadOrders(orders);

            if (autoMode) {
                updateBtnStatus(`收起详情 - 第${page}页`, '#E6A23C');
                const collapseCount = clickAllCollapses();
                if (collapseCount > 0) await sleep(800);
            }

            if (!autoMode) break;

            await sleep(800);
            const hasNext = clickNextPage();
            if (!hasNext) break;
            await sleep(AFTER_PAGE_WAIT);
            page += 1;
        }
        updateBtnStatus('本轮完成，待命', '#67C23A');
    }

    async function executeAutoTaskFlow(commandId = null) {
        if (isAutoRunning) {
            log('已有任务在运行，跳过');
            return;
        }
        isAutoRunning = true;
        try {
            await ackBackendCommand(commandId, 'started', 'ERP页面已收到指令');
            updateBtnStatus('⏳ 设置日期昨天~今天', '#E6A23C');
            await setDateRangeToToday();
            await sleep(1200); // 等待快捷键生效

            const q = clickQueryButton();
            if (!q) log('未找到查询按钮，继续后续流程');
            await sleep(AFTER_QUERY_WAIT);

            updateBtnStatus('⏳ 提取上传+翻页', '#E6A23C');
            await extractAndUpload(true);

            updateBtnStatus('⏳ 刷新列表，保持收起状态', '#E6A23C');
            const reset = clickQueryButton();
            if (reset) await sleep(AFTER_QUERY_WAIT);

            updateBtnStatus('✅ 完成，等待下一轮', '#67C23A');
            await ackBackendCommand(commandId, 'finished', '本轮抓取完成');
        } catch (err) {
            updateBtnStatus('❌ 本轮失败，等待下一轮', '#F56C6C');
            await ackBackendCommand(commandId, 'failed', String(err && err.message ? err.message : err));
            throw err;
        } finally {
            isAutoRunning = false;
        }
    }

    function startPollingBackend() {
        const poll = async () => {
            while (true) {
                await sleep(POLL_INTERVAL);
                if (isAutoRunning) continue;
                try {
                    const data = await getBackendCommand();
                    if (data && data.command === 'query_and_expand') {
                        const commandId = data.command_id || `legacy-${Date.now()}`;
                        if (commandId === lastCommandId) continue;
                        lastCommandId = commandId;
                        log('收到后台指令：query_and_expand', commandId);
                        executeAutoTaskFlow(commandId).catch(err => console.error('自动任务失败', err));
                    }
                } catch (err) {
                    console.error('轮询后台失败', err);
                }
            }
        };
        poll();
    }

    function init() {
        createButtons();
        startPollingBackend();
        log('脚本已初始化 v5.12');
    }

    window.addEventListener('load', () => setTimeout(init, 1000));
})();
