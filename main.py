import os

from fastapi import FastAPI, Depends, HTTPException, Header, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import create_engine, Column, Integer, String, DateTime
from sqlalchemy.orm import declarative_base, sessionmaker, Session
from sqlalchemy import or_
import pandas as pd
import io
import datetime

# 1. 数据库配置 (SQLite)
# SQLite 数据库文件路径，保存在当前目录
SQLALCHEMY_DATABASE_URL = os.getenv("ORDER_DB_URL", "sqlite:///./orders.db")
# 创建数据库引擎，check_same_thread 设为 False 以支持多线程访问（FastAPI 默认多线程）
engine = create_engine(SQLALCHEMY_DATABASE_URL, connect_args={"check_same_thread": False})
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# 2. 数据库模型定义
class OrderModel(Base):
    __tablename__ = "orders" # 表名

    id = Column(Integer, primary_key=True, index=True, autoincrement=True)
    nickname = Column(String, index=True) # 用户昵称
    order_no = Column(String, unique=True, index=True) # 订单号，唯一索引用于自动去重
    platform = Column(String) # 所属平台
    create_time = Column(String) # 下单时间 (这里使用字符串简化处理，如果需要可以改为 DateTime)
    mobile = Column(String, index=True) # 手机号

# 创建所有表 (如果不存在则创建)
Base.metadata.create_all(bind=engine)

# 3. FastAPI 应用实例初始化
app = FastAPI(title="订单管理小系统 API")

# 4. 配置跨域资源共享 (CORS)
# 允许前端 HTML 页面直接在浏览器中双击打开 (Origin 为 null 或 file://)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # 允许所有源，方便本地测试和双击打开 html
    allow_credentials=True,
    allow_methods=["*"], # 允许所有 HTTP 方法
    allow_headers=["*"], # 允许所有请求头
)

# 5. 依赖项及 Pydantic 模型
# 固定鉴权 Token，方便调试
FIXED_TOKEN = os.getenv("ORDER_API_TOKEN", "dev-token")

# 获取数据库会话的依赖项
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# 鉴权依赖项：检查请求头中的 Authorization 或 Token 字段
def verify_token(token: str = Header(default=None, alias="Authorization")):
    # 兼容 Bearer token 格式和直接传递 token
    if not token:
        raise HTTPException(status_code=401, detail="缺少鉴权 Token")
    
    actual_token = token.replace("Bearer ", "") if token.startswith("Bearer ") else token
    
    if actual_token != FIXED_TOKEN:
        raise HTTPException(status_code=403, detail="Token 鉴权失败，拒绝访问")
    return actual_token

# 接收前端数据的 Pydantic 模型
class OrderCreate(BaseModel):
    nickname: str = Field(..., description="用户昵称")
    order_no: str = Field(..., description="订单号")
    platform: str = Field(..., description="所属平台")
    create_time: str = Field(..., description="下单时间")
    mobile: str = Field(..., description="手机号")

# 6. API 路由定义

@app.post("/api/order", summary="接收订单数据")
def create_order(order: OrderCreate, db: Session = Depends(get_db), token: str = Depends(verify_token)):
    """
    接收并保存订单数据，带有 Token 鉴权，根据订单号自动去重。
    """
    # 检查数据库中是否已存在相同的订单号
    existing_order = db.query(OrderModel).filter(OrderModel.order_no == order.order_no).first()
    
    if existing_order:
        return {"code": 200, "msg": f"订单号 {order.order_no} 已存在，自动忽略去重", "data": None}
    
    # 创建新订单记录
    new_order = OrderModel(
        nickname=order.nickname,
        order_no=order.order_no,
        platform=order.platform,
        create_time=order.create_time,
        mobile=order.mobile
    )
    db.add(new_order)
    db.commit() # 提交事务
    db.refresh(new_order) # 刷新实例以获取最新的 ID
    
    return {"code": 200, "msg": "订单创建成功", "data": {"id": new_order.id, "order_no": new_order.order_no}}


@app.get("/api/orders", summary="获取订单列表")
def get_orders(keyword: str = Query(None, description="搜索关键词：订单号/手机号/用户昵称"), db: Session = Depends(get_db)):
    """
    获取订单列表，支持按关键字模糊搜索。不需要鉴权方便前端直接展示。
    """
    # 构建查询
    query = db.query(OrderModel)
    
    # 如果有搜索关键词，则进行多字段模糊匹配 (LIKE)
    if keyword:
        search_pattern = f"%{keyword}%"
        query = query.filter(
            or_(
                OrderModel.order_no.ilike(search_pattern),
                OrderModel.mobile.ilike(search_pattern),
                OrderModel.nickname.ilike(search_pattern)
            )
        )
    
    # 按照 ID 倒序排列 (最新的订单排在前面)
    orders = query.order_by(OrderModel.id.desc()).all()
    
    # 转换格式返回
    result = []
    for order in orders:
        result.append({
            "id": order.id,
            "nickname": order.nickname,
            "order_no": order.order_no,
            "platform": order.platform,
            "create_time": order.create_time,
            "mobile": order.mobile
        })
        
    return {"code": 200, "msg": "查询成功", "data": result}


@app.get("/api/orders/export", summary="导出所有订单为Excel")
def export_orders(db: Session = Depends(get_db)):
    """
    将所有订单数据导出为 Excel 文件。
    """
    # 查询所有订单 (按 ID 倒序)
    orders = db.query(OrderModel).order_by(OrderModel.id.desc()).all()
    
    # 构建数据字典列表
    data = []
    for order in orders:
        data.append({
            "用户昵称": order.nickname,
            "订单号": order.order_no,
            "所属平台": order.platform,
            "下单时间": order.create_time,
            "手机号": order.mobile
        })
    
    # 如果没有数据，创建一个空的 DataFrame，并指定表头
    if not data:
        df = pd.DataFrame(columns=["用户昵称", "订单号", "所属平台", "下单时间", "手机号"])
    else:
        df = pd.DataFrame(data)
    
    # 使用 io.BytesIO 在内存中生成 Excel 文件，不写入磁盘
    stream = io.BytesIO()
    # 使用 openpyxl 引擎写入 Excel
    with pd.ExcelWriter(stream, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="订单列表")
    
    # 将指针移回文件开头
    stream.seek(0)
    
    # 生成当前时间戳作为文件名的一部分
    current_time = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"orders_export_{current_time}.xlsx"
    
    # 返回流式响应，设置内容类型为 Excel，并指定下载的文件名
    return StreamingResponse(
        stream,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"}
    )

# 可以在本地测试时使用的启动代码
if __name__ == "__main__":
    import uvicorn
    # 运行 FastAPI 服务，监听 8000 端口
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
