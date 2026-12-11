

import streamlit as st
import pandas as pd
import sqlite3
import plotly.express as px
import plotly.graph_objects as go
from datetime import date, datetime
from zoneinfo import ZoneInfo
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas
from reportlab.lib.units import mm
import tempfile
import os
import re
import html
import json
import requests
import io
import base64
import wave
import struct
import streamlit.components.v1 as components
from functools import lru_cache
from html.parser import HTMLParser

# =========================================================
# 1. PAGE CONFIGURATION
# =========================================================

st.set_page_config(
    page_title="NutriGrow | Smart Nutrition System",
    page_icon="🌱",
    layout="wide",
    initial_sidebar_state="expanded"
)

DB_PATH = os.path.join(tempfile.gettempdir(), "nutrigrow.db")

# =========================================================
# MULTILINGUAL UI: English / Kannada / Hindi
# Google Translate is used for UI text; if the network is unavailable,
# the app safely falls back to the original English text.
# =========================================================
LANG_CODES = {"English": "en", "ಕನ್ನಡ": "kn"}
SPEECH_CODES = {"English": "en-IN", "ಕನ್ನಡ": "kn-IN"}

@lru_cache(maxsize=6000)
def _translate_cached(text, target):
    """Cached single-string translation; short timeout prevents UI hanging."""
    if not text or target == "en":
        return text
    try:
        from deep_translator import GoogleTranslator
        return GoogleTranslator(source="auto", target=target, timeout=1).translate(text) or text
    except Exception:
        return text

def _translate_many(texts, target):
    """Translate HTML text fragments in batches rather than one HTTP call per fragment."""
    if target == "en":
        return list(texts)
    output = list(texts)
    missing, positions = [], []
    for i, item in enumerate(texts):
        key = (item, target)
        cached = _translate_cached_lookup.get(key)
        if cached is not None:
            output[i] = cached
        elif item and item.strip():
            missing.append(item)
            positions.append(i)
    if missing:
        try:
            from deep_translator import GoogleTranslator
            translator = GoogleTranslator(source="auto", target=target, timeout=1)
            translated = translator.translate_batch(missing)
            for pos, original, result in zip(positions, missing, translated):
                value = result or original
                output[pos] = value
                _translate_cached_lookup[(original, target)] = value
        except Exception:
            # Keep original text if translation service is temporarily unavailable.
            pass
    return output

_translate_cached_lookup = {}

def current_language():
    return st.session_state.get("language_choice", "English")

def T(text):
    if not isinstance(text, str):
        return text
    target = LANG_CODES.get(current_language(), "en")
    if target == "en" or not text.strip():
        return text
    # Do not send CSS/JavaScript to a translation service.
    if "<style" in text.lower() or "<script" in text.lower():
        return text
    return _translate_cached(text, target)

def translate_to(text, language):
    target = LANG_CODES.get(language, "en")
    return _translate_cached(str(text), target)

class _HTMLTextTranslator(HTMLParser):
    """Preserve markup and batch-translate visible text nodes in one request."""
    def __init__(self, target):
        super().__init__(convert_charrefs=False)
        self.target = target
        self.parts = []
        self.text_nodes = []
        self.skip_depth = 0
    def handle_starttag(self, tag, attrs):
        if tag.lower() in ("style", "script"):
            self.skip_depth += 1
        attr_text = "".join(f' {name}="{html.escape(value or "", quote=True)}"' for name, value in attrs)
        self.parts.append(("raw", f"<{tag}{attr_text}>"))
    def handle_endtag(self, tag):
        self.parts.append(("raw", f"</{tag}>"))
        if tag.lower() in ("style", "script") and self.skip_depth:
            self.skip_depth -= 1
    def handle_startendtag(self, tag, attrs):
        attr_text = "".join(f' {name}="{html.escape(value or "", quote=True)}"' for name, value in attrs)
        self.parts.append(("raw", f"<{tag}{attr_text}/>"))
    def handle_data(self, data):
        if self.skip_depth or not data.strip():
            self.parts.append(("raw", data))
        else:
            self.text_nodes.append(data)
            self.parts.append(("text", len(self.text_nodes)-1))
    def handle_entityref(self, name):
        self.parts.append(("raw", f"&{name};"))
    def handle_charref(self, name):
        self.parts.append(("raw", f"&#{name};"))
    def get_html(self):
        translated = _translate_many(self.text_nodes, self.target)
        return "".join(value if kind == "raw" else translated[value] for kind, value in self.parts)

def _translate_display(value):
    if not isinstance(value, str):
        return value
    if "<" in value and ">" in value:
        try:
            parser = _HTMLTextTranslator(LANG_CODES.get(current_language(), "en"))
            parser.feed(value)
            return parser.get_html()
        except Exception:
            return T(value)
    return T(value)

# Patch Streamlit display methods once. Stored values and database keys remain English,
# so changing the display language never changes app logic or existing records.
def _patch_text_method(method_name):
    original = getattr(st, method_name)
    def wrapped(body, *args, **kwargs):
        return original(_translate_display(body), *args, **kwargs)
    setattr(st, method_name, wrapped)

for _method in ("markdown", "title", "header", "subheader", "caption",
                "info", "success", "warning", "error", "exception"):
    if hasattr(st, _method):
        _patch_text_method(_method)

_original_write = st.write
def _translated_write(*args, **kwargs):
    converted = []
    for item in args:
        if isinstance(item, str):
            converted.append(_translate_display(item))
        elif isinstance(item, dict):
            converted.append({T(str(k)): v for k, v in item.items()})
        else:
            converted.append(item)
    return _original_write(*converted, **kwargs)
st.write = _translated_write

def _patch_widget_label(method_name, label_position=0):
    original = getattr(st, method_name)
    def wrapped(*args, **kwargs):
        args = list(args)
        if len(args) > label_position and isinstance(args[label_position], str):
            args[label_position] = T(args[label_position])
        for key in ("placeholder", "help"):
            if isinstance(kwargs.get(key), str):
                kwargs[key] = T(kwargs[key])
        # Keep option values unchanged for program logic; translate only what is shown.
        if method_name in ("selectbox", "radio", "multiselect") and kwargs.get("format_func") is None:
            kwargs["format_func"] = lambda value: T(str(value))
        return original(*args, **kwargs)
    setattr(st, method_name, wrapped)

for _method in ("text_input", "text_area", "number_input", "date_input",
                "time_input", "selectbox", "radio", "multiselect",
                "chat_input", "button", "form_submit_button", "download_button"):
    if hasattr(st, _method):
        _patch_widget_label(_method)

_original_dataframe = st.dataframe
def _translated_dataframe(data, *args, **kwargs):
    try:
        if isinstance(data, pd.DataFrame):
            data = data.copy()
            protected = {"name", "guardian", "phone", "allergies", "id", "child_id"}
            rename_map = {c: T(str(c)) for c in data.columns}
            for column in list(data.columns):
                if str(column).lower() not in protected and data[column].dtype == object:
                    data[column] = data[column].map(lambda v: T(v) if isinstance(v, str) else v)
            data = data.rename(columns=rename_map)
    except Exception:
        pass
    return _original_dataframe(data, *args, **kwargs)
st.dataframe = _translated_dataframe

_original_plotly_chart = st.plotly_chart
def _translated_plotly_chart(figure_or_data, *args, **kwargs):
    try:
        fig = figure_or_data
        if hasattr(fig, "update_layout"):
            layout = fig.layout
            for axis_name in ("xaxis", "yaxis", "xaxis2", "yaxis2"):
                axis = getattr(layout, axis_name, None)
                if axis is not None and getattr(axis, "title", None) and getattr(axis.title, "text", None):
                    setattr(fig.layout[axis_name].title, "text", T(axis.title.text))
            if getattr(layout, "title", None) and getattr(layout.title, "text", None):
                fig.update_layout(title=T(layout.title.text))
            for trace in getattr(fig, "data", []):
                if getattr(trace, "name", None):
                    trace.name = T(trace.name)
    except Exception:
        pass
    return _original_plotly_chart(figure_or_data, *args, **kwargs)
st.plotly_chart = _translated_plotly_chart


# =========================================================
# 2. SESSION STATE
# =========================================================

if "logged_in" not in st.session_state:
    st.session_state.logged_in = False

if "chat_history" not in st.session_state:
    st.session_state.chat_history = []

# =========================================================
# 3. DATABASE
# =========================================================

def connect():
    return sqlite3.connect(DB_PATH, timeout=20)

def initialize_database():

    with connect() as conn:

        conn.execute("""
        CREATE TABLE IF NOT EXISTS children (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            sex TEXT NOT NULL,
            dob TEXT NOT NULL,
            guardian TEXT,
            phone TEXT,
            allergies TEXT,
            created_at TEXT
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS measurements (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            child_id INTEGER NOT NULL,
            measured_on TEXT NOT NULL,
            height REAL NOT NULL,
            weight REAL NOT NULL,
            FOREIGN KEY(child_id) REFERENCES children(id)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            child_id INTEGER NOT NULL,
            reminder TEXT NOT NULL,
            due_date TEXT NOT NULL,
            due_time TEXT DEFAULT '09:00',
            status TEXT DEFAULT 'Pending',
            FOREIGN KEY(child_id) REFERENCES children(id)
        )
        """)

        conn.execute("""
        CREATE TABLE IF NOT EXISTS vaccination_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            child_id INTEGER NOT NULL,
            vaccine_key TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Pending',
            given_on TEXT,
            notes TEXT,
            updated_at TEXT,
            UNIQUE(child_id, vaccine_key),
            FOREIGN KEY(child_id) REFERENCES children(id)
        )
        """)

        # Migrate an older NutriGrow database without deleting saved records.
        reminder_columns = [row[1] for row in conn.execute("PRAGMA table_info(reminders)").fetchall()]
        if "due_time" not in reminder_columns:
            conn.execute("ALTER TABLE reminders ADD COLUMN due_time TEXT DEFAULT '09:00'")
        conn.commit()

initialize_database()

def read_data(sql, params=()):

    with connect() as conn:
        return pd.read_sql_query(sql, conn, params=params)

def write_data(sql, params=()):

    with connect() as conn:
        conn.execute(sql, params)
        conn.commit()

def children_data():
    return read_data("SELECT * FROM children ORDER BY name")

def measurements_data(child_id):

    return read_data(
        "SELECT * FROM measurements WHERE child_id=? ORDER BY measured_on",
        (int(child_id),)
    )

def get_age_months(dob):

    born = datetime.strptime(dob, "%Y-%m-%d").date()
    today = date.today()

    return max(
        0,
        (today.year-born.year)*12
        + today.month-born.month
        - (today.day < born.day)
    )

def format_age(months):

    years = months // 12
    remaining = months % 12

    if years == 0:
        return f"{remaining} months"

    if remaining == 0:
        return f"{years} years"

    return f"{years} years {remaining} months"

def bmi_value(weight, height):

    return weight / ((height / 100) ** 2)

# =========================================================
# 4. NEON THEME
# =========================================================

st.markdown("""
<style>

@import url('https://fonts.googleapis.com/css2?family=Poppins:wght@300;400;500;600;700;800&display=swap');

.stApp {
    background:
    radial-gradient(ellipse at 10% 5%,#17374b 0%,transparent 40%),
    radial-gradient(ellipse at 90% 90%,#292247 0%,transparent 40%),
    #091426;
    font-family:'Poppins',sans-serif;
    color:white;
}

[data-testid="stSidebar"] {
    background:linear-gradient(180deg,#101e35,#192d48);
    border-right:1px solid #42E8F555;
}

[data-testid="stSidebar"] * {
    color:#F4F8FF;
}

h1,h2,h3 {
    color:#A6FF70;
}

p,label {
    color:#E4EFFA;
}

[data-testid="stTextInput"] input,
[data-testid="stNumberInput"] input,
[data-testid="stDateInput"] input,
[data-testid="stTextArea"] textarea {
    background:#182941!important;
    color:white!important;
    border:1px solid #42E8F577!important;
    border-radius:11px!important;
}

[data-baseweb="select"] > div {
    background:#182941!important;
    color:white!important;
    border:1px solid #42E8F577!important;
}

[data-baseweb="select"] span {
    color:white!important;
}

[data-testid="stWidgetLabel"] * {
    color:#E4EFFA!important;
}

.stButton button,
.stDownloadButton button,
[data-testid="stFormSubmitButton"] button {
    background:linear-gradient(90deg,#A6FF70,#42E8F5)!important;
    color:#071A2E!important;
    -webkit-text-fill-color:#071A2E!important;
    font-weight:900!important;
    font-size:16px!important;
    text-shadow:none!important;
    border:0!important;
    border-radius:12px!important;
    min-height:42px;
}

.stButton button:hover {
    color:#071A2E!important;
    -webkit-text-fill-color:#071A2E!important;
    box-shadow:0 0 18px #42E8F588;
}
.stButton button p, .stButton button span, .stDownloadButton button p,\n[data-testid="stFormSubmitButton"] button p { color:#071A2E!important; font-weight:900!important; }

.hero {
    background:linear-gradient(120deg,#142D46,#17414A,#292449);
    border:1px solid #42E8F577;
    border-radius:22px;
    padding:28px;
    margin-bottom:22px;
    box-shadow:0 0 22px #42E8F522;
}

.hero h1 {
    font-size:35px;
    color:#A6FF70;
    font-weight:800;
}

.hero p {
    color:#E4EFFA;
    font-size:15px;
}

.metric-card {
    background:linear-gradient(145deg,#172C46,#101D32);
    border:1px solid #42E8F566;
    border-radius:17px;
    padding:19px;
    min-height:125px;
}

.metric-card.green {border-color:#A6FF7088;}
.metric-card.purple {border-color:#C69AFF88;}
.metric-card.pink {border-color:#FF8FCB88;}

.metric-icon {
    font-size:27px;
}

.metric-label {
    font-size:12px;
    color:#B6C9DC;
    margin-top:8px;
}

.metric-value {
    color:#A6FF70;
    font-size:27px;
    font-weight:800;
}

.food-card {
    background:#14243B;
    border:1px solid #A6FF7066;
    border-radius:17px;
    padding:17px;
    margin-bottom:12px;
}

.info-card {
    background:#14243B;
    border:1px solid #42E8F555;
    border-radius:16px;
    padding:18px;
    margin-bottom:12px;
}

.tip-card {
    background:#172B43;
    border-left:4px solid #42E8F5;
    padding:14px;
    border-radius:10px;
    margin:8px 0;
}

</style>
""", unsafe_allow_html=True)

# =========================================================
# 5. UI FUNCTIONS
# =========================================================

def show_hero(title, subtitle):

    st.markdown(f"""
    <div class="hero">
        <h1>{title}</h1>
        <p>{subtitle}</p>
    </div>
    """, unsafe_allow_html=True)

def show_metric(icon, label, value, color="green"):

    st.markdown(f"""
    <div class="metric-card {color}">
        <div class="metric-icon">{icon}</div>
        <div class="metric-label">{label}</div>
        <div class="metric-value">{value}</div>
    </div>
    """, unsafe_allow_html=True)

def show_child_selector(key):

    children = children_data()

    if children.empty:
        st.info("Register a child first to continue.")
        return None

    ids = children["id"].tolist()

    selected = st.selectbox(
        "Select Child",
        ids,
        format_func=lambda x: children.loc[
            children["id"] == x, "name"
        ].iloc[0],
        key=key
    )

    return children[children["id"] == selected].iloc[0]

# =========================================================
# 6. FOOD RECOMMENDATION ENGINE
# =========================================================

FOOD_IMAGES = {
    "breakfast": "https://images.unsplash.com/photo-1630383249896-424e482df921?w=800",
    "lunch": "https://images.unsplash.com/photo-1596560548464-f010549b84d7?w=800",
    "snack": "https://images.unsplash.com/photo-1571771894821-ce9b6c11b08e?w=800",
    "dinner": "https://images.unsplash.com/photo-1547592180-85f173990554?w=800",
    "fruit": "https://images.unsplash.com/photo-1490474418585-ba9bad8fd0ea?w=800",
    "vegetable": "https://images.unsplash.com/photo-1540420773420-3366772f4999?w=800"
}

def get_food_plan(months):
    """
    General food ideas by age. These are not prescribed portions or diets.
    months is the child's age in completed months.
    """
    if months < 6:
        return {
            "Breakfast": ["Breastfeeding on demand"],
            "Lunch": ["Breastfeeding on demand"],
            "Snack": ["Breastfeeding on demand"],
            "Dinner": ["Breastfeeding on demand"]
        }

    if months < 9:
        return {
            "Breakfast": ["Soft, smooth ragi malt/porridge (thick enough to eat by spoon)"],
            "Lunch": ["Well-mashed rice and dal", "Puréed or mashed soft-cooked vegetables such as pumpkin or carrot"],
            "Snack": ["Mashed ripe banana"],
            "Dinner": ["Soft vegetable khichdi, mashed to a safe consistency",
                       "Pushti Nutrimix porridge only if the product label and Anganwadi/health worker confirm it is suitable"]
        }

    if months < 12:
        return {
            "Breakfast": ["Soft ragi malt", "Soft idli mashed with dal"],
            "Lunch": ["Soft rice, dal and soft-cooked vegetables", "Well-cooked egg, mashed finely if already introduced"],
            "Snack": ["Mashed banana or papaya"],
            "Dinner": ["Thick, soft vegetable khichdi",
                       "Pushti Nutrimix prepared exactly as directed, if age-suitable"]
        }

    if months < 24:
        return {
            "Breakfast": ["Soft vegetable uppitu/upma", "Ragi malt", "Soft idli with dal"],
            "Lunch": ["Rice, dal and soft-cooked vegetables", "Well-cooked egg, cut or mashed safely"],
            "Snack": ["Milk or curd", "Ripe banana or papaya"],
            "Dinner": ["Soft vegetable khichdi", "Pushti Nutrimix only as directed and if age-suitable",
                       "Small serving of soft rava payasa with no added sugar preferred"]
        }

    return {
        "Breakfast": ["Vegetable uppitu/upma, cooked soft", "Ragi malt", "Idli or dosa with mild sambar"],
        "Lunch": ["Rice, dal and soft-cooked vegetables", "Well-cooked egg", "Curd rice with vegetables"],
        "Snack": ["Milk or curd", "Seasonal fruit", "Small, soft millet laddu broken/crumbled into safe pieces",
                  "If desired, only a tiny amount of jaggery occasionally; it is not needed daily"],
        "Dinner": ["Soft vegetable khichdi", "Rava payasa occasionally with little or no added sugar",
                   "Pushti Nutrimix only if suitable for the child's age and prepared as directed"]
    }


def iap_bmi_status(bmi, months, sex):
    """
    Approximate IAP BMI cut-points for Indian children aged 5 to 6.5 years.
    For children below 5, BMI alone must not be used to label nutritional status.
    """
    if months < 60:
        return (
            "Needs age-specific growth-chart assessment",
            "For children under 5, BMI alone is not used to classify underweight/overweight. "
            "Ask the Anganwadi/ANM health worker to review weight-for-length/height."
        )

    # IAP chart values at ages 5, 5.5, 6 and 6.5 years.
    if str(sex).lower().startswith("m"):
        rows = [
            (12.1, 15.7, 18.3),
            (12.2, 15.8, 18.4),
            (12.2, 16.0, 18.6),
            (12.3, 16.1, 18.9)
        ]
    else:
        rows = [
            (11.9, 15.5, 18.0),
            (11.9, 15.7, 18.3),
            (12.0, 15.9, 18.6),
            (12.1, 16.1, 18.9)
        ]

    age_years = months / 12.0
    position = min(max((age_years - 5.0) / 0.5, 0.0), 3.0)
    lower_index = int(position)
    upper_index = min(lower_index + 1, 3)
    fraction = position - lower_index

    low_cut = rows[lower_index][0] + (rows[upper_index][0] - rows[lower_index][0]) * fraction
    over_cut = rows[lower_index][1] + (rows[upper_index][1] - rows[lower_index][1]) * fraction
    obese_cut = rows[lower_index][2] + (rows[upper_index][2] - rows[lower_index][2]) * fraction

    if bmi < low_cut:
        return ("Possible underweight", "BMI is below the IAP 3rd-percentile cut-point. Please confirm on the child's growth chart with a health worker.")
    if bmi >= obese_cut:
        return ("Possible obesity", "BMI is at or above the IAP obesity cut-point. Please arrange a health-worker/paediatric review.")
    if bmi >= over_cut:
        return ("Possible overweight", "BMI is at or above the IAP overweight cut-point. Please confirm on the IAP growth chart with a health worker.")
    return ("Within the IAP reference band", "This BMI is between the IAP 3rd-percentile and overweight cut-points. Continue routine growth monitoring.")


def show_bmi_result(weight, height, months, sex):
    bmi = bmi_value(float(weight), float(height))
    status, note = iap_bmi_status(bmi, months, sex)
    a, b = st.columns([1, 2])
    with a:
        show_metric("📊", "BMI VALUE", f"{bmi:.2f}", "pink")
    with b:
        st.markdown("### BMI Status")
        if status == "Possible underweight":
            st.warning(status)
        elif status == "Possible overweight" or status == "Possible obesity":
            st.warning(status)
        elif status == "Within the IAP reference band":
            st.success(status)
        else:
            st.info(status)
        st.caption(note)
    return bmi


def show_age_food_recommendations(child_name, months, allergies=""):
    st.markdown("### 🍲 Food Ideas for This Child")
    st.caption(f"Age-based suggestions for {child_name}: {format_age(months)}")
    if months < 6:
        st.info("Under 6 months: exclusive breastfeeding is recommended. Do not give ragi malt, Nutrimix, jaggery, eggs, payasa, uppitu or other complementary foods at this age unless a qualified clinician gives specific advice.")
    elif months < 12:
        st.info("6–11 months: continue breastfeeding and introduce complementary foods from around 6 months. Start with soft, thick, mashed textures and gradually increase variety and texture.")
    elif months < 24:
        st.info("12–23 months: continue breastfeeding if possible and offer family foods modified to a soft, safe texture. Plain pasteurised/boiled milk can be offered as part of a varied diet.")
    else:
        st.info("2 years and above: offer a varied family diet with age-safe textures. Keep added sugar, including jaggery, occasional and very limited.")

    allergy_text = str(allergies or "").strip().lower()
    plan = get_food_plan(months)
    cols = st.columns(2)
    for index, (meal, foods) in enumerate(plan.items()):
        with cols[index % 2]:
            st.markdown(f'<div class="food-card"><h3>🌱 {html.escape(meal)}</h3></div>', unsafe_allow_html=True)
            for food in foods:
                allergy_terms = [x.strip() for x in re.split(r"[,;]", allergy_text) if x.strip()]
                if allergy_terms and any(term in food.lower() for term in allergy_terms):
                    st.warning(f"⚠️ Check recorded allergy before offering: {food}")
                else:
                    st.write(f"💚 {food}")

    st.caption(
        "Food safety: eggs must be fully cooked; vegetables must be thoroughly cooked and softened; "
        "break millet laddu into very small soft pieces and avoid hard/whole nuts. "
        "Do not add jaggery or other added sugar to foods for children under 2. "
        "Use Pushti Nutrimix only if its label confirms the child's age suitability and prepare it exactly as directed. "
        "These are general food ideas, not a prescribed diet."
    )

# =========================================================
# 7. LOGIN PAGE
# =========================================================

def login_page():

    st.markdown("<br><br>", unsafe_allow_html=True)

    left, right = st.columns([1.1, 1])

    with left:

        st.markdown("""
        <div style="
        background:linear-gradient(140deg,#132D45,#19414C);
        border:1px solid #42E8F5;
        border-radius:25px;
        padding:32px;
        text-align:center;
        ">
            <div style="font-size:75px">🌱</div>
            <h1 style="font-size:48px;color:#A6FF70">NutriGrow</h1>
            <h3 style="color:#42E8F5">Growing Healthy Together</h3>
            <p>Smart Nutrition & Growth Monitoring System</p>
            <p style="color:#A6FF70">NOURISH • MONITOR • GROW</p>
        </div>
        """, unsafe_allow_html=True)

        st.image(FOOD_IMAGES["lunch"], use_container_width=True)

    with right:

        st.markdown("<br><br>", unsafe_allow_html=True)

        st.title("🌼 Welcome Back!")

        st.write("Anganwadi Worker Login")

        username = st.text_input(
            "Username",
            placeholder="Enter username"
        )

        password = st.text_input(
            "Password",
            type="password",
            placeholder="Enter password"
        )

        if st.button("LOGIN →", use_container_width=True):

            if username == "admin" and password == "1234":

                st.session_state.logged_in = True
                st.rerun()

            else:
                st.error("Incorrect username or password.")

        st.caption("Demo login: admin / 1234")

# =========================================================
# 8. DASHBOARD
# =========================================================

def dashboard():

    show_hero(
        "🌱 NutriGrow Dashboard",
        "Every child deserves a healthy beginning!"
    )

    children = children_data()
    measurements = read_data("SELECT * FROM measurements")
    reminders = read_data(
        "SELECT * FROM reminders WHERE status='Pending'"
    )

    a,b,c,d = st.columns(4)

    with a:
        show_metric("👶","REGISTERED CHILDREN",len(children))

    with b:
        show_metric("📏","GROWTH RECORDS",len(measurements),"purple")

    with c:
        show_metric("🔔","PENDING REMINDERS",len(reminders),"pink")

    with d:
        due = 0
        if not reminders.empty:
            due = sum(
                pd.to_datetime(reminders["due_date"]).dt.date
                <= date.today()
            )
        show_metric("⚠️","REMINDERS DUE",due)

    st.markdown("### ✨ Explore NutriGrow")

    x,y = st.columns(2)

    with x:
        st.image(FOOD_IMAGES["fruit"],use_container_width=True)
        st.markdown("### 🍎 Healthy Nutrition")
        st.write("Discover nutritious and age-appropriate Indian food ideas.")

    with y:
        st.image(FOOD_IMAGES["vegetable"],use_container_width=True)
        st.markdown("### 📊 Growth Monitoring")
        st.write("Track height and weight changes over time.")

    st.markdown("### 📋 Registered Children")

    if children.empty:
        st.info("No children registered yet.")

    else:
        st.dataframe(
            children[["name","sex","dob","guardian"]],
            use_container_width=True,
            hide_index=True
        )

    st.markdown("### 🔔 Upcoming Reminders")

    if reminders.empty:
        st.success("No pending reminders.")

    else:

        for _,r in reminders.iterrows():

            child = children[children["id"] == r["child_id"]]

            name = child.iloc[0]["name"] if not child.empty else "Child"

            st.info(f"{name} – {r['reminder']} – {r['due_date']}")

# =========================================================
# 9. CHILD REGISTRATION
# =========================================================

def registration_page():

    show_hero(
        "👶 Child Registration",
        "Create a profile for every little growing champion."
    )

    st.markdown("### Personal Details")

    with st.form("register_form"):

        a,b = st.columns(2)

        with a:

            name = st.text_input("Child's Full Name")

            sex = st.selectbox(
                "Sex",
                ["Male","Female"]
            )

            dob = st.date_input(
                "Date of Birth",
                value=date(2023,1,1),
                min_value=date(2020,1,1),
                max_value=date.today()
            )

            guardian = st.text_input("Parent / Guardian Name")

        with b:

            phone = st.text_input("Contact Number")

            allergies = st.text_input(
                "Food Allergies",
                placeholder="Example: peanuts, milk"
            )

            height = st.number_input(
                "Initial Height / Length (cm)",
                min_value=30.0,
                max_value=150.0,
                value=85.0
            )

            weight = st.number_input(
                "Initial Weight (kg)",
                min_value=1.0,
                max_value=60.0,
                value=12.0
            )

        measured_on = st.date_input(
            "Measurement Date",
            value=date.today(),
            key="register_measurement_date"
        )

        submit = st.form_submit_button(
            "REGISTER CHILD 🌱",
            use_container_width=True
        )

        if submit:

            if not name.strip() or not guardian.strip():
                st.error("Please enter the child's name and guardian name.")

            elif dob >= date.today():
                st.error("Please enter a valid date of birth.")

            elif measured_on < dob:
                st.error("Measurement date cannot be before date of birth.")

            elif phone and not re.fullmatch(r"[0-9+\-\s]{7,15}",phone):
                st.error("Please enter a valid contact number.")

            else:

                with connect() as conn:

                    cur = conn.execute(
                        """INSERT INTO children
                        (name,sex,dob,guardian,phone,allergies,created_at)
                        VALUES (?,?,?,?,?,?,?)""",
                        (
                            name.strip(),sex,str(dob),
                            guardian.strip(),phone.strip(),
                            allergies.strip(),str(date.today())
                        )
                    )

                    child_id = cur.lastrowid

                    conn.execute(
                        """INSERT INTO measurements
                        (child_id,measured_on,height,weight)
                        VALUES (?,?,?,?)""",
                        (
                            child_id,str(measured_on),height,weight
                        )
                    )

                    conn.commit()

                st.session_state["registered_child_id"] = int(child_id)
                st.success(f"🎉 {name} registered successfully!")
                st.balloons()
                st.rerun()

    # Show the newly registered child's age-based food ideas on this same first data-entry page.
    registered_id = st.session_state.get("registered_child_id")
    if registered_id:
        saved = read_data("SELECT * FROM children WHERE id=?", (int(registered_id),))
        if not saved.empty:
            saved_child = saved.iloc[0]
            age_months = get_age_months(saved_child["dob"])
            st.markdown("---")
            st.markdown("## 🌼 Child's Nutrition Snapshot")
            st.info(f"Child: {saved_child['name']}  •  Age: {format_age(age_months)}")
            initial_records = measurements_data(saved_child["id"])
            if not initial_records.empty:
                latest_initial = initial_records.iloc[-1]
                show_bmi_result(
                    latest_initial["weight"], latest_initial["height"],
                    age_months, saved_child["sex"]
                )
            show_age_food_recommendations(
                saved_child["name"], age_months, saved_child["allergies"]
            )

# =========================================================
# 10. GROWTH TRACKING AND BMI
# =========================================================

def growth_page():

    show_hero(
        "📈 Growth Monitoring",
        "Monitor height, weight and measurement history."
    )

    child = show_child_selector("growth_child")

    if child is None:
        return

    records = measurements_data(child["id"])

    st.markdown(f"### Growth Profile: {child['name']}")

    months = get_age_months(child["dob"])

    st.info(f"Current age: {format_age(months)}")

    with st.form("growth_form"):

        st.markdown("### Add Monthly Measurement")

        a,b = st.columns(2)

        with a:

            measured_on = st.date_input(
                "Measurement Date",
                value=date.today()
            )

            height = st.number_input(
                "Height / Length (cm)",
                min_value=30.0,
                max_value=150.0,
                value=85.0
            )

        with b:

            weight = st.number_input(
                "Weight (kg)",
                min_value=1.0,
                max_value=60.0,
                value=12.0
            )

        save = st.form_submit_button(
            "SAVE MEASUREMENT",
            use_container_width=True
        )

        if save:

            if measured_on < datetime.strptime(child["dob"],"%Y-%m-%d").date():
                st.error("Measurement cannot be before date of birth.")

            elif not records.empty and str(measured_on) <= records["measured_on"].max():
                st.error("Use a new date later than the last recorded measurement.")

            else:

                write_data(
                    """INSERT INTO measurements
                    (child_id,measured_on,height,weight)
                    VALUES (?,?,?,?)""",
                    (
                        int(child["id"]),str(measured_on),height,weight
                    )
                )

                st.success("Measurement saved successfully!")
                st.rerun()

    records = measurements_data(child["id"])

    if records.empty:
        return

    latest = records.iloc[-1]

    bmi = bmi_value(
        float(latest["weight"]),
        float(latest["height"])
    )

    a,b,c = st.columns(3)

    with a:
        show_metric("📏","LATEST HEIGHT",f'{latest["height"]} cm')

    with b:
        show_metric("⚖️","LATEST WEIGHT",f'{latest["weight"]} kg',"purple")

    with c:
        show_metric("📊","CALCULATED BMI",f"{bmi:.2f}","pink")

    st.markdown("### 🩺 BMI Value & Status")
    show_bmi_result(
        latest["weight"], latest["height"], months, child["sex"]
    )

    st.markdown("### 🎯 BMI Speedometer")

    fig = go.Figure(go.Indicator(
        mode="gauge+number",
        value=bmi,
        number={"font":{"color":"#A6FF70","size":35}},
        title={"text":"Calculated BMI","font":{"color":"#42E8F5"}},
        gauge={
            "axis":{"range":[0,35],"tickcolor":"white"},
            "bar":{"color":"#A6FF70"},
            "bgcolor":"#14243B",
            "bordercolor":"#42E8F5",
            "steps":[
                {"range":[0,10],"color":"#28344A"},
                {"range":[10,20],"color":"#214B43"},
                {"range":[20,35],"color":"#49344C"}
            ]
        }
    ))

    fig.update_layout(
        height=280,
        paper_bgcolor="#091426",
        font_color="white"
    )

    st.plotly_chart(fig,use_container_width=True)

    st.caption(
        "BMI is calculated as weight (kg) / height (m)². "
        "This gauge displays the numerical result only; it does not "
        "classify a child's nutritional status."
    )

    records["measured_on"] = pd.to_datetime(records["measured_on"])

    st.markdown("### 📏 Height Progress")

    chart = px.line(
        records,
        x="measured_on",
        y="height",
        markers=True,
        title="Height / Length History"
    )

    chart.update_traces(
        line=dict(color="#42E8F5",width=4),
        marker=dict(size=10)
    )

    chart.update_layout(
        paper_bgcolor="#091426",
        plot_bgcolor="#13233B",
        font_color="white",
        xaxis_title="Date",
        yaxis_title="Height (cm)"
    )

    st.plotly_chart(chart,use_container_width=True)

    st.markdown("### ⚖️ Weight Progress")

    chart2 = px.line(
        records,
        x="measured_on",
        y="weight",
        markers=True,
        title="Weight History"
    )

    chart2.update_traces(
        line=dict(color="#A6FF70",width=4),
        marker=dict(size=10)
    )

    chart2.update_layout(
        paper_bgcolor="#091426",
        plot_bgcolor="#13233B",
        font_color="white",
        xaxis_title="Date",
        yaxis_title="Weight (kg)"
    )

    st.plotly_chart(chart2,use_container_width=True)

    st.markdown("### Measurement History")

    st.dataframe(records,use_container_width=True,hide_index=True)

# =========================================================
# 11. NUTRITION PLANNER
# =========================================================

def nutrition_page():

    show_hero(
        "🥗 Smart Nutrition Studio",
        "Healthy food ideas for happy little champions!"
    )

    child = show_child_selector("food_child")

    if child is None:
        return

    months = get_age_months(child["dob"])

    st.markdown(f"""
    <div class="info-card">
        <h3 style="color:#A6FF70">🌼 Nutrition Profile</h3>
        <p>Child: {html.escape(child['name'])}</p>
        <p>Age: {format_age(months)}</p>
    </div>
    """,unsafe_allow_html=True)

    allergy_text = str(child["allergies"] or "").lower()
    if allergy_text:
        st.warning(
            f"Recorded allergies: {child['allergies']}. "
            "Check every suggested food carefully."
        )

    show_age_food_recommendations(
        child["name"], months, child["allergies"]
    )

    st.markdown("### 🌈 Explore Food Groups")

    a,b = st.columns(2)

    with a:
        st.image(FOOD_IMAGES["fruit"],use_container_width=True)
        st.markdown("### 🍎 Fruits")
        st.write("Banana, papaya, guava and seasonal fruits.")

    with b:
        st.image(FOOD_IMAGES["vegetable"],use_container_width=True)
        st.markdown("### 🥦 Vegetables")
        st.write("Spinach, pumpkin, carrot and seasonal vegetables.")

    st.markdown("### ✨ Healthy Eating Tips")

    tips = [
        "Include different food groups in daily meals.",
        "Include pulses and iron-rich foods.",
        "Use age-appropriate textures.",
        "Maintain safe drinking water and food hygiene.",
        "Check allergies before offering new foods.",
        "Avoid choking hazards and excessive added sugar."
    ]

    for tip in tips:

        st.markdown(
            f'<div class="tip-card">💚 {tip}</div>',
            unsafe_allow_html=True
        )

    st.warning(
        "These are general food ideas, not prescribed diets. "
        "Never give honey to children below 12 months. Avoid whole nuts "
        "and other choking hazards. Follow advice from qualified health staff."
    )

# =========================================================
# 12. HEALTH REMINDERS
# =========================================================

def reminders_page():
    show_hero("🔔 Health & Vaccination Reminders", "Set a date and exact AM/PM time for child health follow-ups.")
    try:
        from streamlit_autorefresh import st_autorefresh
        st_autorefresh(interval=5000, key="nutrigrow_reminder_refresh")
    except Exception:
        st.caption("Automatic checking unavailable; refresh this page to check reminders.")

    child = show_child_selector("reminder_child")
    if child is None:
        return

    st.markdown("### ⏰ Create a reminder")
    local_now = datetime.now(ZoneInfo("Asia/Kolkata"))
    with st.form("reminder_form"):
        reminder = st.selectbox("Reminder Type", [
            "Vaccination follow-up", "Growth measurement", "Health checkup",
            "Deworming follow-up", "Nutrition follow-up", "Other"
        ])
        due = st.date_input("Reminder Date", value=local_now.date())
        c1, c2, c3 = st.columns(3)
        with c1:
            hour = st.selectbox("Hour", list(range(1, 13)), index=((local_now.hour - 1) % 12))
        with c2:
            minute = st.selectbox("Minute", list(range(60)), index=local_now.minute)
        with c3:
            ampm = st.selectbox("AM / PM", ["AM", "PM"], index=0 if local_now.hour < 12 else 1)
        submit = st.form_submit_button("SAVE REMINDER", use_container_width=True)
        if submit:
            hour24 = hour % 12 + (12 if ampm == "PM" else 0)
            due_time_str = f"{hour24:02d}:{minute:02d}"
            write_data(
                "INSERT INTO reminders (child_id,reminder,due_date,due_time,status) VALUES (?,?,?,?, 'Pending')",
                (int(child["id"]), reminder, str(due), due_time_str)
            )
            st.success(f"Reminder saved for {due.strftime('%d %b %Y')} at {hour:02d}:{minute:02d} {ampm}.")
            st.rerun()

    # Enable browser sound/notifications from a direct user click (browser permission rule).
    if st.button("🔔 Enable browser notifications and sound", key="enable_reminder_sound"):
        st.session_state["nutrigrow_sound_enabled"] = True
        components.html("""
        <script>
        if ('Notification' in window && Notification.permission === 'default') {
          Notification.requestPermission();
        }
        try {
          const C = window.AudioContext || window.webkitAudioContext;
          const c = new C(); c.resume();
          const o = c.createOscillator(), g = c.createGain();
          o.connect(g); g.connect(c.destination); o.frequency.value = 660;
          g.gain.setValueAtTime(0.08,c.currentTime); o.start(); o.stop(c.currentTime+0.15);
        } catch(e) {}
        </script>
        """, height=0)
        st.success("Sound enabled. Allow notifications if your browser asks.")

    st.markdown("### 📅 Reminder History")
    records = read_data("SELECT * FROM reminders WHERE child_id=? ORDER BY due_date, due_time", (int(child["id"]),))
    now = datetime.now(ZoneInfo("Asia/Kolkata"))
    due_now = []
    if not records.empty:
        for _, row in records.iterrows():
            try:
                due_dt = datetime.strptime(str(row["due_date"]) + " " + str(row.get("due_time", "09:00"))[:5], "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo("Asia/Kolkata"))
                if row["status"] == "Pending" and due_dt <= now:
                    due_now.append((int(row["id"]), str(row["reminder"]), due_dt))
            except Exception:
                continue

    if due_now:
        st.error("⏰ Reminder due now or overdue!")
        for rid, name, due_dt in due_now:
            st.warning(f"{name} — {due_dt.strftime('%d %b %Y, %I:%M %p')}")
        alerted = set(st.session_state.get("alerted_reminders", []))
        newly_due = [x for x in due_now if x[0] not in alerted]
        if newly_due:
            st.session_state["alerted_reminders"] = list(alerted.union(x[0] for x in newly_due))
            # Browser notification + tone. Notification permission is requested by the button above.
            payload = json.dumps([{"id": x[0], "name": x[1]} for x in newly_due], ensure_ascii=False)
            components.html(f"""
            <script>
            const items = {payload};
            items.forEach(item => {{
              try {{ if ('Notification' in window && Notification.permission === 'granted')
                new Notification('NutriGrow reminder', {{body:item.name}}); }} catch(e) {{}}
            }});
            try {{
              const C = window.AudioContext || window.webkitAudioContext;
              const c = new C(); const o = c.createOscillator(); const g = c.createGain();
              o.type='sine'; o.frequency.value=880; o.connect(g); g.connect(c.destination);
              g.gain.setValueAtTime(0.001,c.currentTime); g.gain.exponentialRampToValueAtTime(0.15,c.currentTime+0.04);
              g.gain.exponentialRampToValueAtTime(0.001,c.currentTime+0.7); o.start(); o.stop(c.currentTime+0.72);
            }} catch(e) {{}}
            </script>
            """, height=0)

    if records.empty:
        st.info("No reminders available.")
    else:
        for _, row in records.iterrows():
            time_label = str(row.get("due_time", "09:00") or "09:00")[:5]
            try:
                display_time = datetime.strptime(time_label, "%H:%M").strftime("%I:%M %p")
            except Exception:
                display_time = time_label
            st.markdown(
                f'<div class="info-card"><b style="color:#42E8F5">{html.escape(str(row["reminder"]))}</b><br>'
                f'Due: {row["due_date"]} • Time: {display_time}<br>Status: {row["status"]}</div>',
                unsafe_allow_html=True
            )
            if row["status"] == "Pending" and st.button(f"Mark completed – {row['id']}", key=f"done_{row['id']}"):
                write_data("UPDATE reminders SET status='Completed' WHERE id=?", (int(row["id"]),))
                st.rerun()

# =========================================================
# 13. PDF REPORT
# =========================================================

def create_pdf(child,records):

    filename = tempfile.mktemp(suffix=".pdf")

    pdf = canvas.Canvas(filename,pagesize=A4)

    width,height = A4

    y = height - 25*mm

    pdf.setFillColorRGB(0.1,0.35,0.32)
    pdf.setFont("Helvetica-Bold",22)
    pdf.drawString(20*mm,y,"NutriGrow Child Health Report")

    y -= 15*mm

    pdf.setFillColorRGB(0,0,0)
    pdf.setFont("Helvetica",11)

    details = [
        f"Child Name: {child['name']}",
        f"Sex: {child['sex']}",
        f"Date of Birth: {child['dob']}",
        f"Guardian: {child['guardian']}",
        f"Contact: {child['phone']}",
        f"Recorded Allergies: {child['allergies']}"
    ]

    for line in details:

        pdf.drawString(20*mm,y,line)
        y -= 8*mm

    y -= 5*mm

    pdf.setFont("Helvetica-Bold",14)
    pdf.drawString(20*mm,y,"Growth Measurement History")

    y -= 10*mm

    pdf.setFont("Helvetica-Bold",9)

    pdf.drawString(20*mm,y,"Date")
    pdf.drawString(65*mm,y,"Height (cm)")
    pdf.drawString(115*mm,y,"Weight (kg)")
    pdf.drawString(160*mm,y,"BMI")

    y -= 7*mm

    pdf.setFont("Helvetica",9)

    for _,row in records.iterrows():

        if y < 25*mm:

            pdf.showPage()
            y = height - 25*mm
            pdf.setFont("Helvetica",9)

        bmi = bmi_value(
            float(row["weight"]),
            float(row["height"])
        )

        pdf.drawString(20*mm,y,str(row["measured_on"]))
        pdf.drawString(65*mm,y,str(row["height"]))
        pdf.drawString(115*mm,y,str(row["weight"]))
        pdf.drawString(160*mm,y,f"{bmi:.2f}")

        y -= 7*mm

    pdf.showPage()
    pdf.save()

    return filename

def reports_page():

    show_hero(
        "📑 Child Health Reports",
        "Download and review individual child records."
    )

    child = show_child_selector("report_child")

    if child is None:
        return

    records = measurements_data(child["id"])

    st.markdown("### 👶 Child Profile")

    st.write({
        "Name":child["name"],
        "Sex":child["sex"],
        "Date of Birth":child["dob"],
        "Guardian":child["guardian"],
        "Phone":child["phone"],
        "Allergies":child["allergies"]
    })

    st.markdown("### 📊 Measurement Records")

    st.dataframe(records,use_container_width=True,hide_index=True)

    if not records.empty:

        st.download_button(
            "⬇️ DOWNLOAD MEASUREMENT CSV",
            records.to_csv(index=False),
            file_name="growth_history.csv",
            mime="text/csv"
        )

        pdf_file = create_pdf(child,records)

        with open(pdf_file,"rb") as f:
            pdf_data = f.read()

        st.download_button(
            "📄 DOWNLOAD CHILD PDF REPORT",
            pdf_data,
            file_name=f"{child['name'].replace(' ','_')}_report.pdf",
            mime="application/pdf",
            use_container_width=True
        )

# =========================================================
# 14. NUTRITION CHATBOT
# =========================================================

def groq_answer(question):
    """Answer general questions in the selected app language using Groq."""
    import requests

    api_key = st.session_state.get("groq_api_key", "").strip()
    if not api_key:
        return (
            "Please enter your Groq API key above to enable general questions."
            if current_language() == "English"
            else "ಸಾಮಾನ್ಯ ಪ್ರಶ್ನೆಗಳಿಗೆ ಉತ್ತರ ಪಡೆಯಲು ದಯವಿಟ್ಟು ನಿಮ್ಮ Groq API ಕೀಲಿಯನ್ನು ನಮೂದಿಸಿ."
        )

    language = current_language()
    if language == "ಕನ್ನಡ":
        language_instruction = (
            "You MUST answer entirely in natural, fluent Kannada (ಕನ್ನಡ). "
            "Do not answer in English unless the user specifically requests English. "
            "Understand questions asked in either Kannada or English and reply in Kannada. "
            "Use simple, clear Kannada that ordinary parents and Anganwadi workers can understand."
        )
    else:
        language_instruction = (
            "Answer entirely in clear, natural English. "
            "Understand general questions, not only nutrition questions."
        )

    system_prompt = (
        "You are NutriGrow's helpful general-purpose AI assistant. "
        + language_instruction +
        " Answer questions clearly and naturally, keeping answers concise but useful. "
        "For child health, nutrition, medicines, diagnosis, or emergencies, provide cautious "
        "general information and advise consulting a qualified healthcare professional. "
        "Never invent a diagnosis or medicine dosage."
    )

    try:
        response = requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            json={
                "model": "openai/gpt-oss-120b",
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": str(question)}
                ],
                "temperature": 0.5,
                "max_tokens": 700
            },
            timeout=35
        )

        if response.status_code != 200:
            try:
                detail = response.json().get("error", {}).get("message", response.text[:300])
            except Exception:
                detail = response.text[:300]
            return f"Groq API error ({response.status_code}): {detail}"

        return response.json()["choices"][0]["message"]["content"].strip()

    except requests.Timeout:
        return (
            "The AI response took too long. Please try again."
            if language == "English"
            else "AI ಉತ್ತರಿಸಲು ಹೆಚ್ಚು ಸಮಯ ತೆಗೆದುಕೊಳ್ಳುತ್ತಿದೆ. ದಯವಿಟ್ಟು ಮತ್ತೆ ಪ್ರಯತ್ನಿಸಿ."
        )
    except Exception as exc:
        return f"I couldn't connect to the AI service: {exc}"

def answer_question(question):
    # General-purpose AI answer; nutrition guidance is handled safely in the system prompt.
    return groq_answer(question)

def _speech_language():
    return "en-IN"

def speak_text(text):
    """Speak a response using the browser's installed speech voices."""
    safe_text = json.dumps(str(text), ensure_ascii=False)
    lang = json.dumps(_speech_language())
    components.html(f"""
    <div style="font-family:Arial;color:#eaf6ff">🔊 {T("Speaking response")}</div>
    <script>
    (function() {{
      if (!('speechSynthesis' in window)) return;
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance({safe_text});
      utterance.lang = {lang};
      utterance.rate = 0.92;
      const chooseVoice = () => {{
        const voices = window.speechSynthesis.getVoices();
        const wanted = {lang}.toLowerCase();
        const voice = voices.find(v => v.lang.toLowerCase() === wanted) ||
                      voices.find(v => v.lang.toLowerCase().startsWith(wanted.slice(0,2)));
        if (voice) utterance.voice = voice;
        window.speechSynthesis.speak(utterance);
      }};
      if (window.speechSynthesis.getVoices().length) chooseVoice();
      else window.speechSynthesis.onvoiceschanged = chooseVoice;
    }})();
    </script>
    """, height=38)

def recognize_voice_recording(audio_bytes):
    """Recognize WAV audio captured by Streamlit's browser audio_input widget."""
    try:
        import speech_recognition as sr
        recognizer = sr.Recognizer()
        recognizer.energy_threshold = 250
        recognizer.dynamic_energy_threshold = True
        with sr.AudioFile(io.BytesIO(audio_bytes)) as source:
            audio_data = recognizer.record(source)
        return recognizer.recognize_google(audio_data, language=_speech_language())
    except sr.UnknownValueError as exc:
        raise RuntimeError("Speech was not clear enough. Please speak slowly and record again.") from exc
    except sr.RequestError as exc:
        raise RuntimeError("Speech recognition service is unavailable. Check your internet connection and try again.") from exc
    except Exception as exc:
        raise RuntimeError("Could not process the recording. Please allow microphone access and record again.") from exc

def _localized_answer(question):
    return answer_question(question)

def assistant_page():
    show_hero(
        "🤖 NutriGrow AI Assistant",
        "Ask any question by typing or speaking in English. Powered by Groq AI."
    )
    st.markdown("### 🔐 Connect your Groq AI key")
    st.caption("Your key is used for this running session and is not saved in the NutriGrow database.")
    api_key = st.text_input(
        "Groq API Key", type="password", key="groq_key_input",
        placeholder="Paste your Groq API key here"
    )
    if api_key.strip():
        st.session_state["groq_api_key"] = api_key.strip()
        st.success("Groq AI is connected for this session.")
    elif not st.session_state.get("groq_api_key"):
        st.info("Enter your Groq API key to enable answers to any general question.")

    st.markdown("### 💬 Ask anything")
    st.caption("The assistant accepts general questions and replies in English.")
    question = st.chat_input("Type any question in English...")
    if question:
        st.session_state.chat_history.append(("You", question))
        with st.spinner("NutriGrow AI is preparing your answer..."):
            answer = answer_question(question)
        st.session_state.chat_history.append(("NutriGrow", answer))
        st.session_state["last_spoken_answer"] = answer
        st.session_state["speak_pending"] = True

    st.markdown("### 🎙️ English Voice Assistant")
    st.caption("Record your question in English, then select Recognize and ask.")
    try:
        audio_value = st.audio_input("Record your question in English", key="nutrigrow_audio_input")
        if audio_value is not None and st.button("🗣️ Recognize and ask", key="recognize_nutrigrow_audio", use_container_width=True):
            with st.spinner("Recognizing your English speech..."):
                try:
                    spoken_question = recognize_voice_recording(audio_value.getvalue())
                    st.success(f"You said: {spoken_question}")
                    st.session_state.chat_history.append(("You", spoken_question))
                    with st.spinner("NutriGrow AI is answering..."):
                        answer = answer_question(spoken_question)
                    st.session_state.chat_history.append(("NutriGrow", answer))
                    st.session_state["last_spoken_answer"] = answer
                    st.session_state["speak_pending"] = True
                    st.rerun()
                except RuntimeError as err:
                    st.error(str(err))
    except Exception:
        st.warning("Audio recording is not available in this browser. Please use the text box or allow microphone access.")

    for sender, message in st.session_state.chat_history:
        with st.chat_message("user" if sender == "You" else "assistant"):
            st.write(message)

    if st.session_state.get("speak_pending") and st.session_state.get("last_spoken_answer"):
        speak_text(st.session_state["last_spoken_answer"])
        st.session_state["speak_pending"] = False

    if st.session_state.get("last_spoken_answer"):
        if st.button("🔊 Read latest answer aloud", key="speak_latest_answer"):
            speak_text(st.session_state["last_spoken_answer"])

    if st.button("Clear Conversation"):
        st.session_state.chat_history = []
        st.session_state.pop("last_spoken_answer", None)
        st.session_state["speak_pending"] = False
        st.rerun()

# =========================================================
# VACCINATION GUIDE (India UIP overview; verify local card/schedule)
# =========================================================
def vaccination_page():
    show_hero("💉 Vaccination Guide", "India's routine immunization schedule overview. Verify each dose with the child's vaccination card and local health worker.")
    schedule = [
      ("At birth", "BCG", "Protects against severe forms of tuberculosis, including TB meningitis."),
      ("At birth", "OPV-0", "Polio prevention; birth dose according to UIP."),
      ("At birth", "Hepatitis B birth dose", "Helps prevent hepatitis B infection; timely birth dose is important."),
      ("6 weeks", "Pentavalent-1, OPV-1, RVV-1, fIPV-1, PCV-1", "Primary protection against selected bacterial/viral infections including polio, rotavirus, Hib and pneumococcal disease."),
      ("10 weeks", "Pentavalent-2, OPV-2, RVV-2", "Second primary doses to build protection."),
      ("14 weeks", "Pentavalent-3, OPV-3, RVV-3, fIPV-2, PCV-2", "Completes primary series doses listed in the UIP."),
      ("9–12 months", "MR-1, PCV booster; JE-1 in endemic areas", "Protection against measles/rubella; booster and JE where locally applicable."),
      ("16–24 months", "MR-2, DPT booster-1, OPV booster; JE-2 in endemic areas", "Follow-up doses/boosters to maintain protection."),
      ("5–6 years", "DPT booster-2", "Booster against diphtheria, pertussis and tetanus as listed in schedule."),
      ("10 years", "Td", "Tetanus and diphtheria booster."),
      ("16 years", "Td", "Tetanus and diphtheria booster."),
    ]
    st.caption("Schedule overview only; dates, catch-up dosing and area-specific vaccines must be confirmed by qualified health staff.")
    child = show_child_selector("vaccine_child")
    df = pd.DataFrame(schedule, columns=["Age", "Vaccines", "Purpose"])
    st.dataframe(df, use_container_width=True, hide_index=True)
    st.markdown("### Vaccine abbreviations")
    st.write("BCG: Bacillus Calmette–Guérin; OPV: oral polio vaccine; RVV: rotavirus vaccine; fIPV: fractional inactivated polio vaccine; PCV: pneumococcal conjugate vaccine; MR: measles-rubella; JE: Japanese encephalitis; Td/DPT: tetanus/diphtheria/pertussis combinations.")
    if child is not None:
        st.info(f"Selected child: {child['name']}. Use the child's vaccination card to record actual dates and verify pending doses with the Anganwadi/ANM health worker.")

# =========================================================
# 15. NAVIGATION
# =========================================================

PAGES = [
    "🏠 Dashboard",
    "👶 Child Registration",
    "📈 Growth Monitoring",
    "🥗 Nutrition Planner",
    "🔔 Health Reminders",
    "💉 Vaccination Guide",
    "📑 Reports",
    "🤖 Nutrition Assistant"
]

if not st.session_state.logged_in:

    login_page()

else:

    with st.sidebar:

        st.markdown("""
        <div style="text-align:center;padding:15px">
            <div style="font-size:55px">🌱</div>
            <h1 style="color:#A6FF70">NutriGrow</h1>
            <p style="color:#42E8F5">SMART CHILDCARE</p>
        </div>
        """,unsafe_allow_html=True)

        st.markdown("---")

        language = st.selectbox(
            "App Language / ಅಪ್ಲಿಕೇಶನ್ ಭಾಷೆ",
            ["English", "ಕನ್ನಡ"],
            key="language_choice"
        )

        selected = st.radio("MAIN MENU", PAGES)
        st.caption("Language applies to menus, page text, food guidance and assistant replies. Translation requires internet.")

        st.markdown("---")

        st.markdown(
            "<p style='color:#A6FF70'>NOURISH • MONITOR • GROW</p>",
            unsafe_allow_html=True
        )

        if st.button("LOGOUT",use_container_width=True):

            st.session_state.logged_in = False
            st.rerun()

    if selected == "🏠 Dashboard":
        dashboard()

    elif selected == "👶 Child Registration":
        registration_page()

    elif selected == "📈 Growth Monitoring":
        growth_page()

    elif selected == "🥗 Nutrition Planner":
        nutrition_page()

    elif selected == "🔔 Health Reminders":
        reminders_page()

    elif selected == "📑 Reports":
        reports_page()

    elif selected == "🤖 Nutrition Assistant":
        assistant_page()

    elif selected == "💉 Vaccination Guide":
        vaccination_page()

