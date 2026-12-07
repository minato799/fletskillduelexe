import json
import queue
import random
import socket
import threading
import time
import flet as ft

ft.ElevatedButton = ft.Button

# === KARDS 二战复古军工调色板 ===
KARDS = {
    "bg_table": "#1A2018",        # 战地指挥桌深橄榄黑绿
    "bg_panel": "#242C22",        # 战术面板军绿
    "card_parchment": "#E6DEC8",  # 做旧牛皮纸卡面
    "card_dark": "#2B3229",       # 暗色铁皮卡牌/日志底色
    "border_brass": "#9E844A",    # 金属黄铜边框
    "border_iron": "#485046",     # 枪管灰铁边框
    "accent_gold": "#D4AF37",     # 军衔金（MP/先手高亮）
    "accent_red": "#8B2626",      # 战报暗红（攻击/敌方）
    "accent_blue": "#2C4D69",     # 盟军钢蓝（防御/己方）
    "accent_green": "#3B5E3C",    # 军团绿（补给/情报）
    "text_ink": "#1C1A17",        # 档案油墨黑
    "text_cream": "#EAE4D3",      # 复古米白
    "text_muted": "#9CA396",      # 褪色军灰
}

DEFAULT_PORT = 5555
MAX_ROUNDS = 12
MAX_HP = 25
MAX_MP = 12
START_HP = 20
START_MP = 1
START_SKILLS = 4
MAX_SKILLS = 9
MAX_ROOM_CLIENTS = 10

SKILLS = {
    "⚔️ 攻击": ("造成等同当前 MP 的伤害", "red"),
    "💥 重击": ("造成 MP+3 伤害 (消耗 2 MP)", "red"),
    "⚡ 冲击": ("固定造成 5 点伤害", "red"),
    "📜 计划": ("MP +3 (上限 12)", "gold"),
    "💚 治疗": ("回复 MP÷2+2 点 HP", "blue"),
    "💣 爆破": ("造成 MP÷2 伤害并等量回血", "red"),
    "🌀 掠夺": ("偷取对手 1 点 MP", "gold"),
    "🎁 补给": ("随机抽 2 个其他技能 (不耗次数)", "green"),
    "👁️ 侦察": ("造成 2 伤并窥破对手 2 张手牌 (不耗次数)", "green"),
}
SKILL_NAMES = list(SKILLS.keys())

EMOTE_CATEGORIES = [
    ("👋 开始", ["哈喽", "向你问好，我的朋友", "祝好运，玩开心"]),
    ("🏁 结束", ["感谢带来这场比赛", "打得不错，我的朋友", "GG！"]),
    ("👍 优秀", ["谢谢", "漂亮的卡组", "感谢"]),
    ("💦 差劲", ["哎哟", "那是个错误", "抱歉"]),
    ("🎉 欢呼", ["漂亮！", "打得不错", "那还挺酷"]),
    ("😏 嘲讽", ["你在打什么注意？", "哇哈哈哈！", "你在开玩笑吗？"]),
    ("⏳ 批评", ["zzz", "该你了", "轮到我了吗？"]),
    ("📢 宣告", ["好痛！", "我们绝不投降！", "该死！"]),
    ("🎖️ 专属", [
        "看啊，看啊，这是谁来了？", "来日再会", "生有涯，艺无涯",
        "英勇献身的好日子", "你好，同志", "义重如山岳，死轻如鸿毛",
        "一场光荣的战斗", "沙漠之狐向您致敬", "赴死之时",
        "人有失手，马有失蹄！", "统治吧！不列颠尼亚！", "幸运之神，眷顾勇者！",
    ]),
]
ALL_EMOTES = [p for _, phrases in EMOTE_CATEGORIES for p in phrases]


def get_local_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def get_max_actions(round_num):
    return min(2, (round_num - 1) // 3 + 1)


def draw_skill(exclude=None):
    pool = [s for s in SKILL_NAMES if s != exclude] if exclude else SKILL_NAMES
    return random.choice(pool)


def deal_initial_skills():
    deck = SKILL_NAMES * 2
    random.shuffle(deck)
    return deck[:START_SKILLS]


def get_live_preview(skill_name, my_mp):
    if skill_name == "⚔️ 攻击":
        return f"预计: {my_mp} 伤害"
    elif skill_name == "💥 重击":
        return f"预计: {my_mp + 3} 伤 (-2 MP)"
    elif skill_name == "⚡ 冲击":
        return "预计: 5 伤害"
    elif skill_name == "📜 计划":
        return f"预计: +{min(3, MAX_MP - my_mp)} MP"
    elif skill_name == "💚 治疗":
        return f"预计: +{(my_mp // 2) + 2} HP"
    elif skill_name == "💣 爆破":
        val = max(1, my_mp // 2)
        return f"预计: {val} 伤 / +{val} HP"
    elif skill_name == "🌀 掠夺":
        return "预计: 偷取 1 MP"
    elif skill_name == "🎁 补给":
        return "免费行动: +2 手牌"
    elif skill_name == "👁️ 侦察":
        return "免费行动: 2 伤 + 窥 2 牌"
    return ""


def use_skill(skill_name, my_hp, my_mp, opp_hp, opp_mp, my_skills, opp_skills, opp_known):
    if skill_name == "⚔️ 攻击":
        opp_hp -= my_mp
    elif skill_name == "💥 重击":
        opp_hp -= my_mp + 3
        my_mp = max(0, my_mp - 2)
    elif skill_name == "⚡ 冲击":
        opp_hp -= 5
    elif skill_name == "📜 计划":
        my_mp += min(3, MAX_MP - my_mp)
    elif skill_name == "💚 治疗":
        heal = (my_mp // 2) + 2
        my_hp += min(heal, MAX_HP - my_hp)
    elif skill_name == "💣 爆破":
        dmg = max(1, my_mp // 2)
        opp_hp -= dmg
        my_hp += min(dmg, MAX_HP - my_hp)
    elif skill_name == "🌀 掠夺":
        stolen = min(1, opp_mp)
        opp_mp -= stolen
        my_mp += min(stolen, MAX_MP - my_mp)
    elif skill_name == "🎁 补给":
        for _ in range(2):
            if len(my_skills) >= MAX_SKILLS:
                break
            my_skills.append(draw_skill(exclude="🎁 补给"))
    elif skill_name == "👁️ 侦察":
        opp_hp -= 2
        unknown_indices = [i for i, k in enumerate(opp_known) if not k]
        reveal_cnt = min(2, len(unknown_indices))
        for idx in random.sample(unknown_indices, reveal_cnt):
            opp_known[idx] = True
    return my_hp, my_mp, opp_hp, opp_mp


class GameState:
    def __init__(self, p1_name="指挥官 1", p2_name="指挥官 2"):
        self.p1_name = p1_name
        self.p2_name = p2_name
        self.reset()

    def reset(self):
        self.hp = [START_HP, START_HP]
        self.mp = [START_MP, START_MP]
        self.skills = [deal_initial_skills(), deal_initial_skills()]
        self.known = [[False] * START_SKILLS, [False] * START_SKILLS]
        self.first_player = random.choice([0, 1])
        self.active_player = self.first_player
        self.turns_played = 0
        self.actions_left = 1
        self.surrender_by = None
        self.last_draw = ""
        self.last_action_log = ""
        self.last_emote_banner = ""
        self.phase = "combat"
        self.begin_turn(first=True)

    @property
    def round_num(self):
        return (self.turns_played // 2) + 1

    @property
    def max_actions(self):
        return get_max_actions(self.round_num)

    def begin_turn(self, first=False):
        p = self.active_player
        self.actions_left = self.max_actions
        if len(self.skills[p]) < MAX_SKILLS:
            drawn = draw_skill()
            self.skills[p].append(drawn)
            self.known[p].append(False)
            self.last_draw = f"补给空投: 获得 [{drawn}]"
        else:
            self.last_draw = f"手牌已满 ({MAX_SKILLS}/{MAX_SKILLS})，未抽取新指令"
        if first:
            first_name = self.p1_name if self.first_player == 0 else self.p2_name
            self.last_action_log = f"战报: 掷骰决定由 [{first_name}] 抢占先手！"

    def apply_skill(self, skill_idx):
        p = self.active_player
        opp = 1 - p
        chosen = self.skills[p].pop(skill_idx)
        self.known[p].pop(skill_idx)
        p_name = self.p1_name if p == 0 else self.p2_name
        before_len = len(self.skills[p])
        self.hp[p], self.mp[p], self.hp[opp], self.mp[opp] = use_skill(
            chosen, self.hp[p], self.mp[p], self.hp[opp], self.mp[opp],
            self.skills[p], self.skills[opp], self.known[opp]
        )
        added = len(self.skills[p]) - before_len
        if added > 0:
            self.known[p].extend([False] * added)
        self.last_action_log = f"战报: [{p_name}] 打出了 {chosen}"
        if chosen not in ("🎁 补给", "👁️ 侦察"):
            self.actions_left -= 1
        if self.hp[0] <= 0 or self.hp[1] <= 0:
            self.phase = "ended"
        elif self.actions_left <= 0 or not self.skills[p]:
            self.end_turn()

    def end_turn(self):
        p = self.active_player
        self.mp[p] = min(MAX_MP, self.mp[p] + 1)
        self.turns_played += 1
        if self.hp[0] <= 0 or self.hp[1] <= 0 or self.turns_played >= MAX_ROUNDS * 2:
            self.phase = "ended"
            return
        self.active_player = 1 - p
        self.begin_turn(first=False)

    def surrender(self, player_idx):
        self.surrender_by = player_idx
        self.hp[player_idx] = 0
        self.phase = "ended"

    def to_snapshot(self, viewer_role, spectators_count=0, pending_swap=None, queue_len=0):
        return {
            "phase": self.phase,
            "round_num": self.round_num,
            "active_player": self.active_player,
            "actions_left": self.actions_left,
            "max_actions": self.max_actions,
            "hp": list(self.hp),
            "mp": list(self.mp),
            "p1_name": self.p1_name,
            "p2_name": self.p2_name,
            "p1_skills": list(self.skills[0]),
            "p2_skills": list(self.skills[1]),
            "p1_known": list(self.known[0]),
            "p2_known": list(self.known[1]),
            "surrender_by": self.surrender_by,
            "last_draw": self.last_draw,
            "last_action_log": self.last_action_log,
            "last_emote_banner": self.last_emote_banner,
            "viewer_role": viewer_role,
            "spectators_count": spectators_count,
            "pending_swap": pending_swap,
            "queue_len": queue_len,
        }


def simulate_action(skill_name, ai_hp, ai_mp, p_hp, p_mp):
    if skill_name == "⚔️ 攻击":
        p_hp -= ai_mp
    elif skill_name == "💥 重击":
        p_hp -= ai_mp + 3
        ai_mp = max(0, ai_mp - 2)
    elif skill_name == "⚡ 冲击":
        p_hp -= 5
    elif skill_name == "📜 计划":
        ai_mp += min(3, MAX_MP - ai_mp)
    elif skill_name == "💚 治疗":
        ai_hp += min((ai_mp // 2) + 2, MAX_HP - ai_hp)
    elif skill_name == "💣 爆破":
        dmg = max(1, ai_mp // 2)
        p_hp -= dmg
        ai_hp += min(dmg, MAX_HP - ai_hp)
    elif skill_name == "🌀 掠夺":
        stolen = min(1, p_mp)
        p_mp -= stolen
        ai_mp += min(stolen, MAX_MP - ai_mp)
    elif skill_name == "👁️ 侦察":
        p_hp -= 2
    return ai_hp, ai_mp, p_hp, p_mp


def evaluate_state(ai_hp, ai_mp, p_hp, p_mp, cards_spent, round_num, max_actions):
    if p_hp <= 0:
        return 10000.0 - cards_spent
    rounds_left = MAX_ROUNDS - round_num
    opp_lethal_risk = (p_mp + 3) * (2 if round_num >= 3 else 1)
    danger_bonus = 2.0 if ai_hp <= opp_lethal_risk else 1.0
    hp_weight = (3.2 if ai_hp <= 9 else (2.3 if ai_hp <= 15 else 1.6)) * danger_bonus
    opp_hp_weight = 2.6 if p_hp <= 10 else 2.0
    mp_weight = max(0.2, min(1.8, rounds_left * 0.25))
    card_cost = 0.5 if round_num >= MAX_ROUNDS - 1 else (3.8 if max_actions == 1 else 3.0)
    return ai_hp * hp_weight - p_hp * opp_hp_weight + (ai_mp - p_mp * 0.7) * mp_weight - cards_spent * card_cost


def ai_choose_next_skill(ai_skills, ai_hp, ai_mp, p_hp, p_mp, actions_left, round_num, max_actions, unknown_opp_cnt=0):
    if not ai_skills or actions_left <= 0:
        return None
    best_score = evaluate_state(ai_hp, ai_mp, p_hp, p_mp, 0, round_num, max_actions)
    best_first_idx = None
    has_lethal = False

    def dfs(remaining_indices, cur_ai_hp, cur_ai_mp, cur_p_hp, cur_p_mp, acts, spent, first_idx):
        nonlocal best_score, best_first_idx, has_lethal
        if spent > 0:
            if cur_p_hp <= 0:
                has_lethal = True
            score = evaluate_state(cur_ai_hp, cur_ai_mp, cur_p_hp, cur_p_mp, spent, round_num, max_actions)
            if score > best_score:
                best_score = score
                best_first_idx = first_idx
        if acts == 0 or cur_p_hp <= 0:
            return
        seen_types = set()
        for idx in remaining_indices:
            sk = ai_skills[idx]
            if sk in ("🎁 补给", "👁️ 侦察") or sk in seen_types:
                continue
            seen_types.add(sk)
            n_ai_hp, n_ai_mp, n_p_hp, n_p_mp = simulate_action(sk, cur_ai_hp, cur_ai_mp, cur_p_hp, cur_p_mp)
            dfs([i for i in remaining_indices if i != idx], n_ai_hp, n_ai_mp, n_p_hp, n_p_mp, acts - 1, spent + 1, idx if first_idx is None else first_idx)

    dfs(list(range(len(ai_skills))), ai_hp, ai_mp, p_hp, p_mp, actions_left, 0, None)
    if not has_lethal:
        if "👁️ 侦察" in ai_skills and (p_hp <= 2 or unknown_opp_cnt > 0):
            return ai_skills.index("👁️ 侦察")
        if "🎁 补给" in ai_skills and len(ai_skills) <= MAX_SKILLS - 2:
            return ai_skills.index("🎁 补给")
    return best_first_idx


def kards_panel(content, is_parchment=False, border_color=None, padding=12, expand=False):
    bg = KARDS["card_parchment"] if is_parchment else KARDS["card_dark"]
    b_col = border_color or (KARDS["border_brass"] if is_parchment else KARDS["border_iron"])
    return ft.Container(
        content=content,
        bgcolor=bg,
        border=ft.border.all(2, b_col),
        border_radius=4,
        padding=padding,
        expand=expand,
        shadow=ft.BoxShadow(
            spread_radius=1,
            blur_radius=6,
            color=ft.Colors.with_opacity(0.55, "#000000"),
            offset=ft.Offset(2, 3),
        ),
    )


def main(page: ft.Page):
    page.title = "随机技能对决 · 战地指挥部 (KARDS Edition)"
    page.bgcolor = KARDS["bg_table"]
    page.theme_mode = ft.ThemeMode.DARK
    page.padding = 16
    page.window.width = 1140
    page.window.height = 760
    page.window.min_width = 920
    page.window.min_height = 660

    state = {
        "mode": "menu",  # menu | ai | local2p | host_setup | join_setup | net_room
        "game": None,
        "show_intel": False,
        "pass_screen": False,
        "emote_open": False,
        "emote_cat_idx": 8,  # 默认选中 🎖️ 专属
        "chat_history": [],
        "net_stop": None,
        "net_send": None,
        "net_snap": None,
        "net_role": 0,
        "net_is_host": False,
        "net_info": "",
    }

    def add_chat(sender, text):
        state["chat_history"].append((sender, text))
        if len(state["chat_history"]) > 30:
            state["chat_history"].pop(0)

    def cleanup_net():
        if state["net_stop"]:
            state["net_stop"].set()
        state["net_stop"] = None
        state["net_send"] = None
        state["net_snap"] = None

    def send_emote_phrase(phrase):
        state["emote_open"] = False
        if state["mode"] in ("ai", "local2p") and state["game"]:
            g = state["game"]
            sender = g.p1_name if state["mode"] == "ai" else (g.p1_name if g.active_player == 0 else g.p2_name)
            g.last_emote_banner = f"📻 {sender}: “{phrase}”"
            if state["mode"] == "ai" and random.random() < 0.75:
                g.last_emote_banner += f"   |   {g.p2_name}: “{random.choice(ALL_EMOTES)}”"
            render()
        elif state["mode"] == "net_room" and state["net_send"]:
            state["net_send"]({"type": "emote", "phrase": phrase})

    def build_emote_drawer():
        if not state["emote_open"]:
            return ft.Container()
        cat_tabs = []
        for idx, (cname, _) in enumerate(EMOTE_CATEGORIES):
            active = idx == state["emote_cat_idx"]
            cat_tabs.append(
                ft.ElevatedButton(
                    cname,
                    bgcolor=KARDS["accent_gold"] if active else KARDS["bg_panel"],
                    color=KARDS["text_ink"] if active else KARDS["text_cream"],
                    style=ft.ButtonStyle(shape=ft.RoundedRectangleBorder(radius=3), padding=8),
                    on_click=lambda e, i=idx: (state.update({"emote_cat_idx": i}), render()),
                )
            )
        _, phrases = EMOTE_CATEGORIES[state["emote_cat_idx"]]
        phrase_btns = [
            ft.ElevatedButton(
                p,
                bgcolor=KARDS["card_parchment"],
                color=KARDS["text_ink"],
                style=ft.ButtonStyle(
                    shape=ft.RoundedRectangleBorder(radius=3),
                    side=ft.BorderSide(1, KARDS["border_brass"]),
                ),
                on_click=lambda e, txt=p: send_emote_phrase(txt),
            )
            for p in phrases
        ]
        return kards_panel(
            ft.Column(
                [
                    ft.Row(
                        [
                            ft.Text("📻 战术电台 / KARDS 指挥官台词", weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                            ft.ElevatedButton(
                                "关闭",
                                bgcolor=KARDS["accent_red"],
                                color=KARDS["text_cream"],
                                on_click=lambda e: (state.update({"emote_open": False}), render()),
                            ),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    ft.Row(cat_tabs, wrap=True, spacing=6),
                    ft.Divider(height=1, color=KARDS["border_iron"]),
                    ft.Row(phrase_btns, wrap=True, spacing=8),
                ],
                spacing=8,
            ),
            border_color=KARDS["accent_gold"],
        )

    def build_skill_card_ui(skill_name, idx, my_mp, interactive, known_flag, on_play):
        desc, color_tag = SKILLS[skill_name]
        tag_color = {
            "red": KARDS["accent_red"],
            "blue": KARDS["accent_blue"],
            "gold": "#8A6D1B",
            "green": KARDS["accent_green"],
        }[color_tag]

        header_badges = [
            ft.Container(
                content=ft.Text(f"#{idx + 1}", size=11, weight=ft.FontWeight.BOLD, color=KARDS["text_cream"]),
                bgcolor=tag_color,
                padding=ft.padding.symmetric(horizontal=6, vertical=2),
                border_radius=2,
            )
        ]
        if known_flag:
            header_badges.append(
                ft.Container(
                    content=ft.Text("已暴露", size=10, weight=ft.FontWeight.BOLD, color=KARDS["text_cream"]),
                    bgcolor=KARDS["accent_red"],
                    padding=ft.padding.symmetric(horizontal=5, vertical=2),
                    border_radius=2,
                )
            )

        card_body = ft.Column(
            [
                ft.Row(header_badges, alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                ft.Text(skill_name, size=17, weight=ft.FontWeight.BOLD, color=KARDS["text_ink"]),
                ft.Text(desc, size=12, color="#3A362E"),
                ft.Container(
                    content=ft.Text(get_live_preview(skill_name, my_mp), size=12, weight=ft.FontWeight.BOLD, color=tag_color),
                    bgcolor=ft.Colors.with_opacity(0.12, tag_color),
                    padding=ft.padding.symmetric(horizontal=6, vertical=3),
                    border_radius=2,
                ),
            ],
            spacing=6,
        )

        card = ft.Container(
            content=card_body,
            width=205,
            height=148,
            bgcolor=KARDS["card_parchment"] if interactive else "#B8B09C",
            border=ft.border.all(2, KARDS["border_brass"] if interactive else KARDS["border_iron"]),
            border_radius=4,
            padding=10,
            opacity=1.0 if interactive else 0.72,
            shadow=ft.BoxShadow(blur_radius=5, color=ft.Colors.with_opacity(0.5, "#000000"), offset=ft.Offset(2, 3)),
            on_click=(lambda e, i=idx: on_play(i)) if interactive else None,
        )
        return card

    def build_combat_board(snap, viewer_role, on_play_skill, on_end_turn, on_surrender, on_restart, on_back_menu, on_send_chat=None, on_approve_swap=None, on_req_swap=None):
        phase = snap["phase"]
        active = snap["active_player"]
        round_num = snap["round_num"]

        def commander_banner(name, hp, mp, is_active, is_p1):
            accent = KARDS["accent_blue"] if is_p1 else KARDS["accent_red"]
            return kards_panel(
                ft.Row(
                    [
                        ft.Row(
                            [
                                ft.Container(width=10, height=36, bgcolor=accent, border_radius=2),
                                ft.Column(
                                    [
                                        ft.Row(
                                            [
                                                ft.Text(name, size=16, weight=ft.FontWeight.BOLD, color=KARDS["text_cream"]),
                                                ft.Container(
                                                    content=ft.Text("行动中", size=11, weight=ft.FontWeight.BOLD, color=KARDS["text_ink"]),
                                                    bgcolor=KARDS["accent_gold"],
                                                    padding=ft.padding.symmetric(horizontal=6, vertical=2),
                                                    border_radius=2,
                                                    visible=is_active and phase == "combat",
                                                ),
                                            ],
                                            spacing=8,
                                        ),
                                        ft.Text(
                                            f"HP 指挥部耐久: {max(0, hp)}/{MAX_HP}    |    MP 军费补给: {mp}/{MAX_MP}",
                                            size=13,
                                            color=KARDS["accent_gold"],
                                            weight=ft.FontWeight.BOLD,
                                        ),
                                    ],
                                    spacing=2,
                                ),
                            ],
                            spacing=10,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                border_color=KARDS["accent_gold"] if (is_active and phase == "combat") else KARDS["border_iron"],
                padding=10,
                expand=True,
            )

        top_hud = ft.Row(
            [
                commander_banner(snap["p1_name"], snap["hp"][0], snap["mp"][0], active == 0, True),
                kards_panel(
                    ft.Column(
                        [
                            ft.Text(f"第 {round_num} / {MAX_ROUNDS} 回合", size=15, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                            ft.Text(
                                f"本回合剩余指令: {snap['actions_left']} / {snap['max_actions']}" if phase == "combat" else "战役已结束",
                                size=12,
                                color=KARDS["text_cream"],
                            ),
                            ft.Text(
                                f"观战席: {snap.get('spectators_count', 0)} 人" if snap.get("spectators_count", 0) > 0 else "KARDS 战术桌面",
                                size=11,
                                color=KARDS["text_muted"],
                            ),
                        ],
                        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                        spacing=2,
                    ),
                    border_color=KARDS["border_brass"],
                    padding=10,
                ),
                commander_banner(snap["p2_name"], snap["hp"][1], snap["mp"][1], active == 1, False),
            ],
            spacing=10,
        )

        # 战报与电台横幅
        log_items = []
        if snap.get("last_emote_banner"):
            log_items.append(
                ft.Container(
                    content=ft.Text(snap["last_emote_banner"], size=13, weight=ft.FontWeight.BOLD, color=KARDS["text_ink"]),
                    bgcolor=KARDS["accent_gold"],
                    padding=ft.padding.symmetric(horizontal=10, vertical=4),
                    border_radius=3,
                )
            )
        if snap.get("last_action_log"):
            log_items.append(ft.Text(f"▸ {snap['last_action_log']}", size=13, weight=ft.FontWeight.BOLD, color=KARDS["text_cream"]))
        if snap.get("last_draw") and viewer_role == active and phase == "combat":
            log_items.append(ft.Text(f"▸ {snap['last_draw']}", size=13, color=KARDS["accent_gold"]))
        if snap.get("pending_swap"):
            swap_row = [
                ft.Text(f"🔔 {snap['pending_swap']} 申请加入对战席！", size=13, weight=ft.FontWeight.BOLD, color="#8CE99A")
            ]
            if on_approve_swap and viewer_role in (0, 1):
                swap_row.append(
                    ft.ElevatedButton("同意替换", bgcolor=KARDS["accent_green"], color=KARDS["text_cream"], on_click=lambda e: on_approve_swap())
                )
            log_items.append(ft.Row(swap_row, spacing=10))

        battle_feed = kards_panel(
            ft.Column(log_items if log_items else [ft.Text("战地电台静默中...", color=KARDS["text_muted"])], spacing=4),
            padding=10,
        )

        # 结束结算界面
        if phase == "ended":
            sb = snap.get("surrender_by")
            if sb == 0:
                res_title = f"🏳️ {snap['p1_name']} 投降 · {snap['p2_name']} 获胜"
            elif sb == 1:
                res_title = f"🏳️ {snap['p2_name']} 投降 · {snap['p1_name']} 获胜"
            elif snap["hp"][0] == snap["hp"][1]:
                res_title = "🤝 势均力敌 · 战役平局"
            elif snap["hp"][0] > snap["hp"][1]:
                res_title = f"🏆 {snap['p1_name']} 赢得战役胜利！"
            else:
                res_title = f"🏆 {snap['p2_name']} 赢得战役胜利！"

            end_actions = [
                ft.ElevatedButton("📻 战术表情", bgcolor=KARDS["bg_panel"], color=KARDS["accent_gold"], on_click=lambda e: (state.update({"emote_open": not state["emote_open"]}), render())),
                ft.ElevatedButton("返回指挥部主页", bgcolor=KARDS["accent_red"], color=KARDS["text_cream"], on_click=lambda e: on_back_menu()),
            ]
            if on_restart:
                end_actions.insert(0, ft.ElevatedButton("⚔️ 再来一局", bgcolor=KARDS["accent_gold"], color=KARDS["text_ink"], on_click=lambda e: on_restart()))

            center_area = kards_panel(
                ft.Column(
                    [
                        ft.Text("🏁 战役结算报告", size=14, color=KARDS["text_muted"]),
                        ft.Text(res_title, size=24, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                        ft.Text(
                            f"{snap['p1_name']} 剩余 HP: {max(0, snap['hp'][0])} | MP: {snap['mp'][0]}    VS    {snap['p2_name']} 剩余 HP: {max(0, snap['hp'][1])} | MP: {snap['mp'][1]}",
                            size=14,
                            color=KARDS["text_cream"],
                        ),
                        ft.Row(end_actions, spacing=12),
                    ],
                    horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                    spacing=12,
                ),
                border_color=KARDS["accent_gold"],
                padding=24,
            )
        else:
            # 战斗主区：支持“己方手牌”与“敌方情报”切换
            if viewer_role in (0, 1):
                my_skills = snap["p1_skills"] if viewer_role == 0 else snap["p2_skills"]
                my_known = snap["p1_known"] if viewer_role == 0 else snap["p2_known"]
                my_mp = snap["mp"][viewer_role]
                opp_name = snap["p2_name"] if viewer_role == 0 else snap["p1_name"]
                opp_skills = snap["p2_skills"] if viewer_role == 0 else snap["p1_skills"]
                opp_known = snap["p2_known"] if viewer_role == 0 else snap["p1_known"]
                opp_mp = snap["mp"][1 - viewer_role]
                can_act = active == viewer_role and not (state["mode"] == "ai" and active == 1)

                revealed_cnt = sum(1 for k in opp_known if k)
                intel_btn_label = (
                    "🔙 返回己方手牌"
                    if state["show_intel"]
                    else f"🔍 敌方情报 ({revealed_cnt}/{len(opp_skills)} 已探明)"
                )

                toolbar_btns = [
                    ft.ElevatedButton(
                        intel_btn_label,
                        bgcolor=KARDS["accent_green"] if state["show_intel"] else KARDS["bg_panel"],
                        color=KARDS["text_cream"],
                        on_click=lambda e: (state.update({"show_intel": not state["show_intel"]}), render()),
                    ),
                    ft.ElevatedButton(
                        "📻 战术表情",
                        bgcolor=KARDS["bg_panel"],
                        color=KARDS["accent_gold"],
                        on_click=lambda e: (state.update({"emote_open": not state["emote_open"]}), render()),
                    ),
                ]
                if can_act:
                    toolbar_btns.append(
                        ft.ElevatedButton(
                            "⏭️ 结束回合 (+1 MP)",
                            bgcolor=KARDS["accent_blue"],
                            color=KARDS["text_cream"],
                            on_click=lambda e: on_end_turn(),
                        )
                    )
                if on_surrender:
                    toolbar_btns.append(
                        ft.ElevatedButton(
                            "🏳️ 投降",
                            bgcolor=KARDS["accent_red"],
                            color=KARDS["text_cream"],
                            on_click=lambda e: on_surrender(),
                        )
                    )

                if state["show_intel"]:
                    revealed_cards = [
                        build_skill_card_ui(sk, i, opp_mp, False, True, None)
                        for i, (sk, k) in enumerate(zip(opp_skills, opp_known))
                        if k
                    ]
                    hidden_cnt = len(opp_skills) - len(revealed_cards)
                    intel_content = [
                        ft.Text(
                            f"🔍 敌方指挥官 [{opp_name}] 情报档案 — 共 {len(opp_skills)} 张手牌，已探明 {len(revealed_cards)} 张，未知暗牌 {hidden_cnt} 张",
                            size=14,
                            weight=ft.FontWeight.BOLD,
                            color=KARDS["accent_gold"],
                        ),
                    ]
                    if revealed_cards:
                        intel_content.append(ft.Row(revealed_cards, wrap=True, spacing=10, run_spacing=10))
                    else:
                        intel_content.append(
                            ft.Text("尚未侦察到任何敌方手牌，使用 [👁️ 侦察] 可立即窥破敌方 2 张手牌！", color=KARDS["text_muted"])
                        )
                    center_area = kards_panel(ft.Column(intel_content, spacing=10), border_color=KARDS["accent_green"], padding=14)
                else:
                    hand_cards = [
                        build_skill_card_ui(sk, i, my_mp, can_act, my_known[i] if i < len(my_known) else False, on_play_skill)
                        for i, sk in enumerate(my_skills)
                    ]
                    status_hint = (
                        "轮到你行动：点击下方牛皮纸指令卡出招"
                        if can_act
                        else f"⏳ 等待 [{opp_name}] 决策中..."
                    )
                    center_area = kards_panel(
                        ft.Column(
                            [
                                ft.Row(
                                    [
                                        ft.Text(f"手牌指令栏 ({len(my_skills)}/{MAX_SKILLS})", size=15, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                                        ft.Text(status_hint, size=13, color=KARDS["text_cream"]),
                                    ],
                                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                                ),
                                ft.Row(
                                    hand_cards if hand_cards else [ft.Text("(当前无可用手牌，请点击结束回合)", color=KARDS["text_muted"])],
                                    wrap=True,
                                    spacing=10,
                                    run_spacing=10,
                                ),
                            ],
                            spacing=10,
                        ),
                        padding=14,
                    )
                toolbar = ft.Row(toolbar_btns, wrap=True, spacing=10)
            else:
                # 观战席视图
                toolbar_btns = [
                    ft.ElevatedButton("📻 战术表情", bgcolor=KARDS["bg_panel"], color=KARDS["accent_gold"], on_click=lambda e: (state.update({"emote_open": not state["emote_open"]}), render())),
                ]
                if on_req_swap:
                    toolbar_btns.append(
                        ft.ElevatedButton("⚔️ 申请上场替换", bgcolor=KARDS["accent_green"], color=KARDS["text_cream"], on_click=lambda e: on_req_swap())
                    )
                toolbar_btns.append(
                    ft.ElevatedButton("退出房间", bgcolor=KARDS["accent_red"], color=KARDS["text_cream"], on_click=lambda e: on_back_menu())
                )
                toolbar = ft.Row(toolbar_btns, spacing=10)
                center_area = kards_panel(
                    ft.Column(
                        [
                            ft.Text("👁️ 战地观战席（双方手牌公开）", size=15, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                            ft.Text(f"{snap['p1_name']}: {' | '.join(snap['p1_skills'])}", color=KARDS["text_cream"]),
                            ft.Text(f"{snap['p2_name']}: {' | '.join(snap['p2_skills'])}", color=KARDS["text_cream"]),
                        ],
                        spacing=8,
                    ),
                    padding=14,
                )

        sections = [top_hud, battle_feed, build_emote_drawer(), center_area]
        if phase == "combat":
            sections.append(toolbar)

        # 联机模式底部聊天栏
        if on_send_chat:
            chat_input = ft.TextField(
                hint_text="输入战地频道消息并回车发送...",
                bgcolor=KARDS["bg_table"],
                border_color=KARDS["border_iron"],
                color=KARDS["text_cream"],
                height=40,
                expand=True,
                on_submit=lambda e: (on_send_chat(e.control.value), setattr(e.control, "value", ""), page.update()),
            )
            chat_lines = [
                ft.Text(f"[{s}]: {t}", size=12, color=KARDS["accent_gold"] if s == "系统" else KARDS["text_cream"])
                for s, t in state["chat_history"][-5:]
            ]
            sections.append(
                kards_panel(
                    ft.Column(
                        [
                            ft.Text("💬 联机战地电报频道", size=12, weight=ft.FontWeight.BOLD, color=KARDS["text_muted"]),
                            ft.Column(chat_lines, spacing=2),
                            ft.Row(
                                [
                                    chat_input,
                                    ft.ElevatedButton(
                                        "发送",
                                        bgcolor=KARDS["accent_blue"],
                                        color=KARDS["text_cream"],
                                        on_click=lambda e: (on_send_chat(chat_input.value), setattr(chat_input, "value", ""), page.update()),
                                    ),
                                ],
                                spacing=8,
                            ),
                        ],
                        spacing=6,
                    ),
                    padding=10,
                )
            )

        return ft.Column(sections, spacing=10, scroll=ft.ScrollMode.AUTO, expand=True)

    # === 联机房主与客户端逻辑 ===
    def start_net_host(port):
        cleanup_net()
        stop_ev = threading.Event()
        state["net_stop"] = stop_ev
        state["net_is_host"] = True
        state["chat_history"] = []
        sessions = {}
        seats = [0, None]
        swap_queue = []
        next_cid = 1
        game = GameState("房主", "(等待加入)")
        game.phase = "lobby"
        state["game"] = game

        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("0.0.0.0", port))
            srv.listen(MAX_ROOM_CLIENTS)
        except OSError as e:
            state["net_info"] = f"端口绑定失败: {e}"
            render()
            return

        def get_role(cid):
            return 0 if seats[0] == cid else (1 if seats[1] == cid else 2)

        def sync_and_broadcast():
            game.p1_name = "房主" if seats[0] == 0 else (sessions[seats[0]][1] if seats[0] in sessions else "(空位)")
            game.p2_name = "房主" if seats[1] == 0 else (sessions[seats[1]][1] if seats[1] in sessions else "(等待加入)")
            while swap_queue and (swap_queue[0] not in sessions or get_role(swap_queue[0]) != 2):
                swap_queue.pop(0)
            req_name = sessions[swap_queue[0]][1] if swap_queue else None
            spec_cnt = sum(1 for c in sessions if get_role(c) == 2)
            state["net_role"] = get_role(0)
            state["net_snap"] = game.to_snapshot(state["net_role"], spec_cnt, req_name, len(swap_queue))
            for cid, (conn, _) in list(sessions.items()):
                try:
                    snap = game.to_snapshot(get_role(cid), spec_cnt, req_name, len(swap_queue))
                    conn.sendall((json.dumps({"type": "state", "snapshot": snap}, ensure_ascii=False) + "\n").encode("utf-8"))
                except Exception:
                    pass
            render()

        def broadcast_msg(sender, text):
            add_chat(sender, text)
            for _, (conn, _) in list(sessions.items()):
                try:
                    conn.sendall((json.dumps({"type": "chat", "sender": sender, "text": text}, ensure_ascii=False) + "\n").encode("utf-8"))
                except Exception:
                    pass
            sync_and_broadcast()

        def handle_net_cmd(cid, msg):
            if cid not in sessions:
                return
            _, cname = sessions[cid]
            role = get_role(cid)
            mtype = msg.get("type")
            if mtype == "chat":
                txt = str(msg.get("text", "")).strip()[:200]
                if txt:
                    broadcast_msg(cname, txt)
            elif mtype == "emote":
                phrase = str(msg.get("phrase", ""))
                if phrase in ALL_EMOTES:
                    game.last_emote_banner = f"📻 {cname}: “{phrase}”"
                    broadcast_msg(cname, phrase)
            elif mtype == "request_swap" and role == 2:
                if game.phase != "combat" and (seats[0] is None or seats[1] is None):
                    seats[1 if seats[1] is None else 0] = cid
                    broadcast_msg("系统", f"{cname} 加入了对战席")
                elif cid not in swap_queue:
                    swap_queue.append(cid)
                    broadcast_msg("系统", f"{cname} 申请加入对战席")
            elif mtype == "approve_swap" and role in (0, 1) and swap_queue:
                nxt = swap_queue.pop(0)
                if nxt in sessions and game.phase != "combat":
                    seats[role] = nxt
                    broadcast_msg("系统", f"席位交接：{sessions[nxt][1]} 上场")
            elif mtype == "surrender" and role in (0, 1) and game.phase == "combat":
                game.surrender(role)
                sync_and_broadcast()
            elif mtype == "action" and role in (0, 1) and game.phase == "combat" and game.active_player == role:
                val = msg.get("value")
                if val == "end":
                    game.end_turn()
                elif isinstance(val, int) and 0 <= val < len(game.skills[role]):
                    game.apply_skill(val)
                sync_and_broadcast()

        def client_reader(cid, conn, cname):
            try:
                for line in conn.makefile("r", encoding="utf-8"):
                    if stop_ev.is_set() or not line:
                        break
                    handle_net_cmd(cid, json.loads(line))
            except Exception:
                pass
            if cid in sessions:
                sessions.pop(cid, None)
                r = get_role(cid)
                if r in (0, 1):
                    seats[r] = None
                    if game.phase == "combat":
                        game.surrender(r)
                broadcast_msg("系统", f"{cname} 离开了房间")

        def accept_loop():
            nonlocal next_cid
            while not stop_ev.is_set():
                try:
                    conn, addr = srv.accept()
                    cid = next_cid
                    next_cid += 1
                    cname = f"指挥官#{cid} ({addr[0].split('.')[-1]})"
                    sessions[cid] = (conn, cname)
                    if seats[1] is None and game.phase != "combat":
                        seats[1] = cid
                    elif seats[0] is None and game.phase != "combat":
                        seats[0] = cid
                    threading.Thread(target=client_reader, args=(cid, conn, cname), daemon=True).start()
                    broadcast_msg("系统", f"{cname} 进入了房间")
                except Exception:
                    break
            try:
                srv.close()
            except Exception:
                pass

        def host_send(obj):
            mtype = obj.get("type")
            role = get_role(0)
            if mtype == "chat":
                txt = str(obj.get("text", "")).strip()[:200]
                if txt:
                    broadcast_msg("房主", txt)
            elif mtype == "emote":
                phrase = obj.get("phrase", "")
                game.last_emote_banner = f"📻 房主: “{phrase}”"
                broadcast_msg("房主", phrase)
            elif mtype == "start_match" and seats[0] is not None and seats[1] is not None:
                if swap_queue:
                    nxt = swap_queue.pop(0)
                    if nxt in sessions:
                        seats[1 if seats[1] != 0 else 0] = nxt
                game.reset()
                sync_and_broadcast()
            elif mtype == "approve_swap" and swap_queue:
                nxt = swap_queue.pop(0)
                if nxt in sessions:
                    target = 1 if seats[1] is None else (0 if seats[0] is None else 1)
                    seats[target] = nxt
                    broadcast_msg("系统", f"房主同意了 {sessions[nxt][1]} 的上场申请")
            elif mtype == "surrender" and role in (0, 1) and game.phase == "combat":
                game.surrender(role)
                sync_and_broadcast()
            elif mtype == "action" and role in (0, 1) and game.phase == "combat" and game.active_player == role:
                val = obj.get("value")
                if val == "end":
                    game.end_turn()
                elif isinstance(val, int) and 0 <= val < len(game.skills[role]):
                    game.apply_skill(val)
                sync_and_broadcast()

        state["net_send"] = host_send
        state["net_info"] = f"本机 IP: {get_local_ip()}  |  端口: {port}"
        state["mode"] = "net_room"
        threading.Thread(target=accept_loop, daemon=True).start()
        sync_and_broadcast()

    def start_net_join(ip, port):
        cleanup_net()
        stop_ev = threading.Event()
        state["net_stop"] = stop_ev
        state["net_is_host"] = False
        state["chat_history"] = []
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.connect((ip, port))
        except OSError as e:
            state["net_info"] = f"连接失败: {e}"
            render()
            return

        def client_send(obj):
            try:
                sock.sendall((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
            except Exception:
                stop_ev.set()

        def reader():
            try:
                for line in sock.makefile("r", encoding="utf-8"):
                    if stop_ev.is_set() or not line:
                        break
                    msg = json.loads(line)
                    if msg.get("type") == "state":
                        state["net_snap"] = msg["snapshot"]
                        state["net_role"] = msg["snapshot"]["viewer_role"]
                        render()
                    elif msg.get("type") == "chat":
                        add_chat(msg.get("sender", ""), msg.get("text", ""))
                        render()
            except Exception:
                pass
            if not stop_ev.is_set():
                state["mode"] = "menu"
                render()

        state["net_send"] = client_send
        state["net_info"] = f"已连接至指挥部: {ip}:{port}"
        state["mode"] = "net_room"
        threading.Thread(target=reader, daemon=True).start()
        render()

    # === 主视图渲染分发 ===
    def render():
        page.controls.clear()
        mode = state["mode"]

        if mode == "menu":
            local_ip = get_local_ip()
            rules_col = ft.Column(
                [
                    ft.Text("📜 战地作战条令（完整移植 v6 规则）", size=15, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                    ft.Text(f"• 初始 {START_HP} HP / {START_MP} MP / {START_SKILLS} 张指令卡（上限 {MAX_SKILLS} 张），最多 {MAX_ROUNDS} 回合。", size=13, color=KARDS["text_cream"]),
                    ft.Text("• 行动次数：第 1–3 回合每回合 1 次；第 4 回合起每回合 2 次；[补给] 与 [侦察] 为免费行动。", size=13, color=KARDS["text_cream"]),
                    ft.Text("• 情报侦察：使用 [👁️ 侦察] 可永久揭露敌方 2 张手牌，随时点击 [敌方情报] 查阅已探明手牌。", size=13, color=KARDS["text_cream"]),
                    ft.Divider(height=1, color=KARDS["border_iron"]),
                    ft.Row(
                        [
                            ft.Container(
                                content=ft.Text(f"{k}: {v[0]}", size=12, color=KARDS["text_ink"], weight=ft.FontWeight.BOLD),
                                bgcolor=KARDS["card_parchment"],
                                padding=ft.padding.symmetric(horizontal=8, vertical=4),
                                border_radius=3,
                            )
                            for k, v in SKILLS.items()
                        ],
                        wrap=True,
                        spacing=6,
                        run_spacing=6,
                    ),
                ],
                spacing=6,
            )

            def start_ai(e):
                g = GameState("指挥官 (你)", "🤖 参谋部 AI")
                state.update({"mode": "ai", "game": g, "show_intel": False, "emote_open": False})
                render()
                maybe_trigger_ai()

            def start_2p(e):
                g = GameState("指挥官 1", "指挥官 2")
                state.update({"mode": "local2p", "game": g, "show_intel": False, "pass_screen": True, "emote_open": False})
                render()

            menu_view = ft.Column(
                [
                    kards_panel(
                        ft.Row(
                            [
                                ft.Column(
                                    [
                                        ft.Text("⚔️ 随 机 技 能 对 决", size=28, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                                        ft.Text("RANDOM SKILL DUEL · KARDS TACTICAL EDITION (v6 FULL)", size=12, color=KARDS["text_muted"]),
                                    ],
                                    spacing=2,
                                ),
                                ft.Text(f"本机局域网 IP: {local_ip}", size=13, color=KARDS["text_cream"]),
                            ],
                            alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                        ),
                        border_color=KARDS["accent_gold"],
                        padding=18,
                    ),
                    ft.Row(
                        [
                            ft.ElevatedButton(
                                "🎖️ 单人战役 (挑战 DFS 智能 AI)",
                                bgcolor=KARDS["accent_gold"],
                                color=KARDS["text_ink"],
                                height=48,
                                on_click=start_ai,
                            ),
                            ft.ElevatedButton(
                                "👥 本地双人 (同屏防偷看传阅)",
                                bgcolor=KARDS["accent_blue"],
                                color=KARDS["text_cream"],
                                height=48,
                                on_click=start_2p,
                            ),
                            ft.ElevatedButton(
                                "📡 创建联机房间 (含观战/聊天)",
                                bgcolor=KARDS["accent_green"],
                                color=KARDS["text_cream"],
                                height=48,
                                on_click=lambda e: (state.update({"mode": "host_setup", "net_info": ""}), render()),
                            ),
                            ft.ElevatedButton(
                                "🔗 加入联机房间",
                                bgcolor=KARDS["bg_panel"],
                                color=KARDS["text_cream"],
                                height=48,
                                on_click=lambda e: (state.update({"mode": "join_setup", "net_info": ""}), render()),
                            ),
                        ],
                        wrap=True,
                        spacing=12,
                    ),
                    kards_panel(rules_col, padding=16),
                ],
                spacing=14,
                scroll=ft.ScrollMode.AUTO,
            )
            page.add(menu_view)

        elif mode == "ai":
            g = state["game"]

            def on_play(idx):
                if g.phase == "combat" and g.active_player == 0:
                    g.apply_skill(idx)
                    state["show_intel"] = False
                    render()
                    maybe_trigger_ai()

            def on_end():
                if g.phase == "combat" and g.active_player == 0:
                    g.end_turn()
                    state["show_intel"] = False
                    render()
                    maybe_trigger_ai()

            page.add(
                build_combat_board(
                    g.to_snapshot(0),
                    0,
                    on_play,
                    on_end,
                    lambda: (g.surrender(0), render()),
                    lambda: (g.reset(), state.update({"show_intel": False}), render(), maybe_trigger_ai()),
                    lambda: (state.update({"mode": "menu"}), render()),
                )
            )

        elif mode == "local2p":
            g = state["game"]
            p = g.active_player
            p_name = g.p1_name if p == 0 else g.p2_name

            if g.phase == "combat" and state["pass_screen"]:
                page.add(
                    kards_panel(
                        ft.Column(
                            [
                                ft.Text(f"第 {g.round_num}/{MAX_ROUNDS} 回合 · 席位交接", size=14, color=KARDS["text_muted"]),
                                ft.Text(f"请将设备交给 [{p_name}]", size=24, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                                ft.Text("为防止手牌情报泄露，请确认对手已移开视线后点击下方按钮查看指令。", size=13, color=KARDS["text_cream"]),
                                ft.ElevatedButton(
                                    f"我已就位，查看 {p_name} 的手牌",
                                    bgcolor=KARDS["accent_gold"],
                                    color=KARDS["text_ink"],
                                    height=46,
                                    on_click=lambda e: (state.update({"pass_screen": False}), render()),
                                ),
                            ],
                            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                            spacing=14,
                        ),
                        border_color=KARDS["accent_gold"],
                        padding=30,
                    )
                )
            else:
                def on_play_2p(idx):
                    prev_turn = g.turns_played
                    g.apply_skill(idx)
                    state["show_intel"] = False
                    if g.phase == "combat" and g.turns_played != prev_turn:
                        state["pass_screen"] = True
                    render()

                def on_end_2p():
                    g.end_turn()
                    state["show_intel"] = False
                    if g.phase == "combat":
                        state["pass_screen"] = True
                    render()

                page.add(
                    build_combat_board(
                        g.to_snapshot(p),
                        p,
                        on_play_2p,
                        on_end_2p,
                        lambda: (g.surrender(p), render()),
                        lambda: (g.reset(), state.update({"pass_screen": True, "show_intel": False}), render()),
                        lambda: (state.update({"mode": "menu"}), render()),
                    )
                )

        elif mode == "host_setup":
            port_field = ft.TextField(label="监听端口", value=str(DEFAULT_PORT), width=220, bgcolor=KARDS["bg_table"])
            page.add(
                kards_panel(
                    ft.Column(
                        [
                            ft.Text("📡 建立局域网战术联机房间", size=20, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                            ft.Text(f"本机局域网 IP 地址: {get_local_ip()}（请告知对手此 IP）", size=14, color=KARDS["text_cream"]),
                            port_field,
                            ft.Text(state["net_info"], color="#FF8787"),
                            ft.Row(
                                [
                                    ft.ElevatedButton(
                                        "启动房间服务器",
                                        bgcolor=KARDS["accent_gold"],
                                        color=KARDS["text_ink"],
                                        on_click=lambda e: start_net_host(int(port_field.value or DEFAULT_PORT)),
                                    ),
                                    ft.ElevatedButton(
                                        "返回主菜单",
                                        bgcolor=KARDS["bg_panel"],
                                        color=KARDS["text_cream"],
                                        on_click=lambda e: (state.update({"mode": "menu"}), render()),
                                    ),
                                ],
                                spacing=10,
                            ),
                        ],
                        spacing=12,
                    ),
                    border_color=KARDS["accent_gold"],
                    padding=20,
                )
            )

        elif mode == "join_setup":
            ip_field = ft.TextField(label="房主 IP 地址", value=get_local_ip(), width=260, bgcolor=KARDS["bg_table"])
            port_field = ft.TextField(label="端口号", value=str(DEFAULT_PORT), width=160, bgcolor=KARDS["bg_table"])
            page.add(
                kards_panel(
                    ft.Column(
                        [
                            ft.Text("🔗 接入联机作战室", size=20, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                            ft.Row([ip_field, port_field], spacing=10),
                            ft.Text(state["net_info"], color="#FF8787"),
                            ft.Row(
                                [
                                    ft.ElevatedButton(
                                        "立即连接",
                                        bgcolor=KARDS["accent_gold"],
                                        color=KARDS["text_ink"],
                                        on_click=lambda e: start_net_join(ip_field.value.strip(), int(port_field.value or DEFAULT_PORT)),
                                    ),
                                    ft.ElevatedButton(
                                        "返回主菜单",
                                        bgcolor=KARDS["bg_panel"],
                                        color=KARDS["text_cream"],
                                        on_click=lambda e: (state.update({"mode": "menu"}), render()),
                                    ),
                                ],
                                spacing=10,
                            ),
                        ],
                        spacing=12,
                    ),
                    border_color=KARDS["accent_gold"],
                    padding=20,
                )
            )

        elif mode == "net_room":
            snap = state["net_snap"]
            if not snap:
                page.add(ft.Text("正在同步战地房间数据...", color=KARDS["accent_gold"]))
            elif snap["phase"] == "lobby":
                lobby_btns = [
                    ft.ElevatedButton("📻 战术表情", bgcolor=KARDS["bg_panel"], color=KARDS["accent_gold"], on_click=lambda e: (state.update({"emote_open": not state["emote_open"]}), render())),
                    ft.ElevatedButton("退出房间", bgcolor=KARDS["accent_red"], color=KARDS["text_cream"], on_click=lambda e: (cleanup_net(), state.update({"mode": "menu"}), render())),
                ]
                if state["net_is_host"]:
                    lobby_btns.insert(
                        0,
                        ft.ElevatedButton(
                            "⚔️ 开始对决",
                            bgcolor=KARDS["accent_gold"],
                            color=KARDS["text_ink"],
                            on_click=lambda e: state["net_send"]({"type": "start_match"}),
                        ),
                    )
                if snap.get("pending_swap") and state["net_role"] in (0, 1):
                    lobby_btns.insert(
                        0,
                        ft.ElevatedButton(
                            f"同意 {snap['pending_swap']} 上场",
                            bgcolor=KARDS["accent_green"],
                            color=KARDS["text_cream"],
                            on_click=lambda e: state["net_send"]({"type": "approve_swap"}),
                        ),
                    )
                chat_field = ft.TextField(
                    hint_text="大厅频道发言...",
                    bgcolor=KARDS["bg_table"],
                    expand=True,
                    on_submit=lambda e: (state["net_send"]({"type": "chat", "text": e.control.value}), setattr(e.control, "value", "")),
                )
                page.add(
                    ft.Column(
                        [
                            kards_panel(
                                ft.Column(
                                    [
                                        ft.Text("📡 联机战术备战室", size=20, weight=ft.FontWeight.BOLD, color=KARDS["accent_gold"]),
                                        ft.Text(state["net_info"], size=13, color=KARDS["text_muted"]),
                                        ft.Text(
                                            f"对战席: {snap['p1_name']}   VS   {snap['p2_name']}   |   观战人数: {snap.get('spectators_count', 0)}",
                                            size=16,
                                            weight=ft.FontWeight.BOLD,
                                            color=KARDS["text_cream"],
                                        ),
                                        ft.Row(lobby_btns, spacing=10),
                                    ],
                                    spacing=10,
                                ),
                                border_color=KARDS["accent_gold"],
                                padding=18,
                            ),
                            build_emote_drawer(),
                            kards_panel(
                                ft.Column(
                                    [
                                        ft.Column([ft.Text(f"[{s}]: {t}", size=13, color=KARDS["text_cream"]) for s, t in state["chat_history"][-8:]], spacing=3),
                                        ft.Row([chat_field, ft.ElevatedButton("发送", on_click=lambda e: (state["net_send"]({"type": "chat", "text": chat_field.value}), setattr(chat_field, "value", "")))]),
                                    ],
                                    spacing=8,
                                ),
                                padding=12,
                            ),
                        ],
                        spacing=10,
                    )
                )
            else:
                page.add(
                    build_combat_board(
                        snap,
                        state["net_role"],
                        lambda idx: state["net_send"]({"type": "action", "value": idx}),
                        lambda: state["net_send"]({"type": "action", "value": "end"}),
                        lambda: state["net_send"]({"type": "surrender"}),
                        (lambda: state["net_send"]({"type": "start_match"})) if state["net_is_host"] else None,
                        lambda: (cleanup_net(), state.update({"mode": "menu"}), render()),
                        on_send_chat=lambda txt: state["net_send"]({"type": "chat", "text": txt}) if txt.strip() else None,
                        on_approve_swap=lambda: state["net_send"]({"type": "approve_swap"}),
                        on_req_swap=lambda: state["net_send"]({"type": "request_swap"}),
                    )
                )

        page.update()

    def maybe_trigger_ai():
        g = state["game"]
        if state["mode"] != "ai" or not g or g.phase != "combat" or g.active_player != 1:
            return

        def ai_worker():
            while state["mode"] == "ai" and g.phase == "combat" and g.active_player == 1:
                time.sleep(0.75)
                unk = sum(1 for k in g.known[0] if not k)
                idx = ai_choose_next_skill(
                    g.skills[1], g.hp[1], g.mp[1], g.hp[0], g.mp[0],
                    g.actions_left, g.round_num, g.max_actions, unknown_opp_cnt=unk
                )
                if idx is None:
                    g.end_turn()
                else:
                    g.apply_skill(idx)
                    if random.random() < 0.25:
                        g.last_emote_banner = f"📻 {g.p2_name}: “{random.choice(ALL_EMOTES)}”"
                render()

        threading.Thread(target=ai_worker, daemon=True).start()

    render()


ft.run(main)
