#!/bin/bash
# create_full_review.sh
# يجمع كل ملفات الأكواد في السيرفر — مع استبعاد المجلدات المطلوبة

OUTPUT="server_review.txt"
> "$OUTPUT"

# ─────────────────────────────────────────────
# 🎨 الألوان
# ─────────────────────────────────────────────
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

echo -e "${YELLOW}🎬 MizPlex — Full Code Review Dump${NC}"
echo ""

# ─────────────────────────────────────────────
# 📌 الاستبعادات (المجلدات)
# ─────────────────────────────────────────────
EXCLUDE_DIRS=(
    "data"
    "back"
    "backups"
	"ali"
    ".backups"
    "logs"
    "static"
    "__pycache__"
    ".git"
    "venv"
    "env"
    ".venv"
    "node_modules"
)

echo -e "${YELLOW}📂 المجلدات المستبعدة:${NC}"
for dir in "${EXCLUDE_DIRS[@]}"; do
    echo "   ❌ $dir"
done
echo ""

# ─────────────────────────────────────────────
# 📌 الترويسة
# ─────────────────────────────────────────────
cat >> "$OUTPUT" << 'EOF'
═══════════════════════════════════════════════════════════════
  🎬 MizPlex — Full Server Code Review
═══════════════════════════════════════════════════════════════

EOF

echo "📅 التاريخ: $(date)" >> "$OUTPUT"
echo "📁 المسار: $(pwd)" >> "$OUTPUT"
echo "🖥️  الجهاز: $(hostname)" >> "$OUTPUT"
echo "🐍 Python: $(python3 --version 2>/dev/null || echo 'N/A')" >> "$OUTPUT"
echo "" >> "$OUTPUT"

# ─────────────────────────────────────────────
# 📌 المجلدات المستبعدة (توثيق)
# ─────────────────────────────────────────────
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "  ⚠️  المجلدات المستبعدة" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "" >> "$OUTPUT"
for dir in "${EXCLUDE_DIRS[@]}"; do
    echo "   ❌ $dir/" >> "$OUTPUT"
done
echo "   ❌ *.sh (كل سكربتات الشِل)" >> "$OUTPUT"
echo "   ❌ *.bash (كل سكربتات الشِل)" >> "$OUTPUT"
echo "" >> "$OUTPUT"
echo "" >> "$OUTPUT"

# ─────────────────────────────────────────────
# 📌 هيكل المشروع (بعد الاستبعاد)
# ─────────────────────────────────────────────
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "  📂 هيكل المشروع (بدون المستبعدات)" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "" >> "$OUTPUT"

if command -v tree &>/dev/null; then
    TREE_IGNORE="__pycache__|.git|venv|env|.venv|node_modules|*.pyc|*.log|server_review.txt|*.db|*.sqlite*|*.sh|*.bash"
    for dir in "${EXCLUDE_DIRS[@]}"; do
        TREE_IGNORE="$TREE_IGNORE|$dir"
    done
    tree -a -I "$TREE_IGNORE" >> "$OUTPUT"
else
    find . -type f \
        -not -path '*/__pycache__/*' \
        -not -path '*/.git/*' \
        -not -path '*/venv/*' \
        -not -path '*/env/*' \
        -not -path '*/.venv/*' \
        -not -path '*/node_modules/*' \
        -not -path '*/data/*' \
        -not -path '*/back/*' \
        -not -path '*/backups/*' \
        -not -path '*/.backups/*' \
        -not -path '*/logs/*' \
        -not -path '*/static/*' \
        -not -name "*.pyc" \
        -not -name "*.log" \
        -not -name "server_review.txt" \
        -not -name "*.db" \
        -not -name "*.sqlite*" \
        -not -name "*.sh" \
        -not -name "*.bash" \
        | sort >> "$OUTPUT"
fi

echo "" >> "$OUTPUT"
echo "" >> "$OUTPUT"

# ─────────────────────────────────────────────
# 📌 جمع كل الملفات (مع الاستبعادات)
# ─────────────────────────────────────────────
echo -e "${YELLOW}📝 جمع الملفات...${NC}"
echo ""

FILE_COUNT=0

# ✅ استخدام process substitution بدل subshell
# ✅ استخدام -print0 لمعالجة الأسماء العربية
while IFS= read -r -d '' file; do
    clean_file="${file#./}"

    echo "" >> "$OUTPUT"
    echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
    echo "  📄 FILE: $clean_file" >> "$OUTPUT"
    echo "  📊 الحجم: $(wc -l < "$file" 2>/dev/null || echo 0) سطر | $(wc -c < "$file" 2>/dev/null || echo 0) بايت" >> "$OUTPUT"
    echo "  🕐 آخر تعديل: $(stat -c %y "$file" 2>/dev/null | cut -d'.' -f1)" >> "$OUTPUT"
    echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
    echo "" >> "$OUTPUT"
    cat "$file" >> "$OUTPUT" 2>/dev/null
    echo "" >> "$OUTPUT"
    echo "" >> "$OUTPUT"

    FILE_COUNT=$((FILE_COUNT + 1))
    echo -e "  ✅ [${FILE_COUNT}] ${clean_file}"

done < <(find . -type f \
    -not -path '*/__pycache__/*' \
    -not -path '*/.git/*' \
    -not -path '*/venv/*' \
    -not -path '*/env/*' \
    -not -path '*/.venv/*' \
    -not -path '*/node_modules/*' \
    -not -path '*/data/*' \
    -not -path '*/back/*' \
    -not -path '*/backups/*' \
    -not -path '*/.backups/*' \
    -not -path '*/logs/*' \
    -not -path '*/static/*' \
    -not -name "*.pyc" \
    -not -name "*.log" \
    -not -name "server_review.txt" \
    -not -name "*.db" \
    -not -name "*.sqlite*" \
    -not -name "*.sh" \
    -not -name "*.bash" \
    \( -name "*.py" -o -name "*.js" -o -name "*.ts" -o -name "*.jsx" -o -name "*.tsx" \
    -o -name "*.html" -o -name "*.htm" -o -name "*.css" -o -name "*.scss" \
    -o -name "*.sass" -o -name "*.less" -o -name "*.json" -o -name "*.yaml" \
    -o -name "*.yml" -o -name "*.toml" -o -name "*.ini" -o -name "*.cfg" \
    -o -name "*.conf" -o -name "*.sql" \
    -o -name "*.xml" -o -name "*.md" -o -name "*.txt" -o -name "*.j2" \
    -o -name "*.jinja" -o -name "*.jinja2" \) \
    -print0 2>/dev/null | sort -z)

# ─────────────────────────────────────────────
# 📌 الإحصائيات النهائية
# ─────────────────────────────────────────────
TOTAL_LINES=$(wc -l < "$OUTPUT")
FILE_SIZE=$(du -h "$OUTPUT" | cut -f1)

echo "" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "  ✅ انتهى الـ Dump بنجاح" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "" >> "$OUTPUT"
echo "📊 الإحصائيات النهائية:" >> "$OUTPUT"
echo "   • عدد الملفات: $FILE_COUNT" >> "$OUTPUT"
echo "   • إجمالي الأسطر: $TOTAL_LINES" >> "$OUTPUT"
echo "   • الحجم: $FILE_SIZE" >> "$OUTPUT"
echo "   • التاريخ: $(date)" >> "$OUTPUT"
echo "" >> "$OUTPUT"

# ─────────────────────────────────────────────
# 📌 تنبيه أمني
# ─────────────────────────────────────────────
echo "" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "  ⚠️  تنبيه أمني" >> "$OUTPUT"
echo "═══════════════════════════════════════════════════════════════" >> "$OUTPUT"
echo "" >> "$OUTPUT"
echo "راجع الأسرار قبل المشاركة:" >> "$OUTPUT"
echo "  • api_key / API_KEY" >> "$OUTPUT"
echo "  • secret / SECRET" >> "$OUTPUT"
echo "  • token / TOKEN" >> "$OUTPUT"
echo "  • password / PASSWORD" >> "$OUTPUT"
echo "" >> "$OUTPUT"

echo ""
echo -e "${GREEN}✅ تم إنشاء: $OUTPUT${NC}"
echo -e "${GREEN}📊 الحجم: $FILE_SIZE${NC}"
echo -e "${GREEN}📄 الأسطر: $TOTAL_LINES${NC}"
echo -e "${GREEN}📁 الملفات: $FILE_COUNT${NC}"
echo ""

# ─────────────────────────────────────────────
# 🔍 فحص الأسرار
# ─────────────────────────────────────────────
echo -e "${YELLOW}🔍 فحص الأسرار المحتملة...${NC}"
echo ""

SECRETS=$(grep -nE "(api_key|apikey|API_KEY|secret|SECRET|password|PASSWORD|token|TOKEN)\s*[=:]\s*['\"][^'\"]{10,}" "$OUTPUT" | head -20)

if [ -n "$SECRETS" ]; then
    echo -e "${RED}⚠️  تم إيجاد أسرار محتملة!${NC}"
    echo ""
    echo "$SECRETS" | head -20
    echo ""
    echo -e "${YELLOW}💡 راجعها قبل الإرسال: nano $OUTPUT${NC}"
else
    echo -e "${GREEN}✅ لا توجد أسرار واضحة${NC}"
fi

echo ""
echo -e "${GREEN}🎉 انتهى بنجاح${NC}"