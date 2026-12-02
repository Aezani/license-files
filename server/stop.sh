#!/bin/bash
# 🛑 إيقاف نظيف لـ MizPlex

PORT=${1:-9909}

echo "🔍 البحث عن عمليات على المنفذ $PORT..."
PIDS=$(lsof -t -i ":$PORT" 2>/dev/null)

if [ -z "$PIDS" ]; then
    echo "✅ لا توجد عمليات على المنفذ $PORT"
    exit 0
fi

echo "📍 عمليات: $PIDS"
echo "🛑 إرسال SIGTERM..."

for PID in $PIDS; do
    kill -15 "$PID" 2>/dev/null
done

# انتظر 3 ثوانٍ
sleep 3

# تحقق
PIDS=$(lsof -t -i ":$PORT" 2>/dev/null)
if [ -z "$PIDS" ]; then
    echo "✅ تم الإيقاف بنجاح"
    exit 0
fi

echo "⚠️  لم تستجب — إيقاف قسري..."
for PID in $PIDS; do
    kill -9 "$PID" 2>/dev/null
done

sleep 1
if lsof -t -i ":$PORT" > /dev/null 2>&1; then
    echo "❌ فشل الإيقاف"
    exit 1
else
    echo "✅ تم الإيقاف قسرياً"
fi
