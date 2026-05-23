# -*- coding: utf-8 -*-
"""
微信消息机器人 —— Agent 接入版
架构：微信消息 → pywechat 接收 → 你的 Agent → pywechat 回复

运行前：微信已登录，以管理员身份运行终端
"""

import os
import sys
import time
import random
import warnings
import shutil
from concurrent.futures import ThreadPoolExecutor

import anthropic
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8', errors='replace', line_buffering=True)
sys.stderr = io.TextIOWrapper(sys.stderr.buffer, encoding='utf-8', errors='replace', line_buffering=True)

warnings.filterwarnings('ignore')
sys.path.insert(0, os.path.dirname(__file__))

# ================================================================
#  第一步：Claude Agent 配置
# ================================================================

# DeepSeek Anthropic 兼容接口
_client = anthropic.Anthropic(
    api_key='YOUR_API_KEY_HERE',
    base_url='https://api.deepseek.com/anthropic',
)

# 每个聊天窗口独立维护对话历史，key = chat_name
_histories: dict[str, list] = {}

# 历史消息最多保留多少轮（超出后裁剪最早的）
MAX_HISTORY_TURNS = 20

SYSTEM_PROMPT = """你是一个微信智能助手，帮助用户处理和回复微信消息。

规则：
- 回复要简洁自然，像真人发微信一样，不要过于正式
- 群聊中只回复与你相关的问题，不要随意插话
- 收到文件时，确认已收到并说明文件名
- 如果问题超出你的能力范围，礼貌说明
- 默认使用中文回复"""


def my_agent(
    text: str,
    sender: str,
    chat_name: str,
    file_path: str = None,
) -> str:
    """
    每条消息都会调用这个函数，返回值就是微信的回复内容。

    参数：
        text      : 消息的文本内容（文件消息时为文件名）
        sender    : 消息发送人的昵称
        chat_name : 来自哪个聊天窗口（好友名或群名）
        file_path : 文件已保存到本地的路径（仅文件消息时有值，其余为 None）

    返回：
        str  : 要发送的回复内容
        ''   : 空字符串表示不回复
    """
    if chat_name not in _histories:
        _histories[chat_name] = []

    # 构造用户消息
    user_content = f"{sender}: {text}"
    if file_path:
        user_content += f"\n[文件已保存至本地：{os.path.basename(file_path)}，路径：{file_path}]"

    _histories[chat_name].append({"role": "user", "content": user_content})

    # 裁剪过长的历史（保留最近 N 轮，每轮 2 条）
    max_msgs = MAX_HISTORY_TURNS * 2
    if len(_histories[chat_name]) > max_msgs:
        _histories[chat_name] = _histories[chat_name][-max_msgs:]

    response = _client.messages.create(
        model="deepseek-v4-pro",
        max_tokens=2000,
        system=SYSTEM_PROMPT,
        messages=_histories[chat_name],
    )

    # 推理模型会先返回 ThinkingBlock，取第一个 TextBlock
    reply = next(b.text for b in response.content if hasattr(b, 'text'))
    _histories[chat_name].append({"role": "assistant", "content": reply})
    return reply


# ================================================================
#  第二步：基础配置
# ================================================================

# ★ 全局监听模式（True=监听所有人，False=只监听 WATCH_TARGETS）
GLOBAL_MODE = True

# 全局模式：扫描间隔（秒）
SCAN_INTERVAL = 5

# 要监听的群聊或好友名称（微信里显示的名字）— 仅 GLOBAL_MODE=False 时生效
WATCH_TARGETS = [
    '老婆大人',
]

# 群聊中只响应 @我 的消息（True=只处理@我，False=所有消息都处理）
GROUP_AT_ONLY = True

# 我在群里的昵称（用于识别 @我，留空则不过滤）
MY_NAME_IN_GROUP = ''  # 例如 '张三'

# 收到文件时自动保存到这个目录
FILE_SAVE_DIR = r'C:\Users\1\Desktop\微信接收文件'

# 每轮监听时长（仅 GLOBAL_MODE=False 时生效）
POLL_DURATION = '5min'

# 回复前随机延时（秒），模拟人工操作
REPLY_DELAY = (1.5, 3.5)

# ================================================================
#  核心逻辑（无需修改）
# ================================================================

import win32gui
from pywinauto import Desktop as _Desktop
from pyweixin import Navigator, AutoReply, Tools
from pyweixin.utils import scan_for_new_messages
from pyweixin.Uielements import Lists, Edits

def _get_wechat_main_win():
    """轻量版：只找窗口句柄，不重置位置"""
    hwnd = win32gui.FindWindow('Qt51514QWindowIcon', '微信')
    if hwnd == 0:
        hwnd = win32gui.FindWindow('Qt51514QWindowIcon', 'Weixin')
    if hwnd == 0:
        return None
    return _Desktop(backend='uia').window(handle=hwnd)

# 微信聊天文件存放目录（用于检测新文件）
try:
    _WECHAT_FILE_DIR = Tools.where_chatfiles_folder()
except Exception:
    _WECHAT_FILE_DIR = None


def _is_file_message(text: str) -> bool:
    """判断是否为文件消息"""
    file_keywords = ['[文件]', '[图片]', '[视频]', '.pdf', '.docx', '.xlsx',
                     '.zip', '.rar', '.mp4', '.png', '.jpg']
    return any(kw in text for kw in file_keywords)


def _save_and_get_path(filename: str) -> str | None:
    """尝试从微信文件目录找到对应文件并复制到 FILE_SAVE_DIR"""
    if not _WECHAT_FILE_DIR or not os.path.exists(_WECHAT_FILE_DIR):
        return None
    os.makedirs(FILE_SAVE_DIR, exist_ok=True)
    # 在微信文件目录中搜索文件名
    clean_name = filename.replace('[文件]', '').strip()
    for root, _, files in os.walk(_WECHAT_FILE_DIR):
        for f in files:
            if f == clean_name or clean_name in f:
                src = os.path.join(root, f)
                dst = os.path.join(FILE_SAVE_DIR, f)
                try:
                    shutil.copy2(src, dst)
                    return dst
                except Exception:
                    return src
    return None


def _should_reply(text: str, chat_name: str, is_group: bool) -> bool:
    """判断这条消息是否需要 Agent 处理"""
    if not is_group:
        return True
    if not GROUP_AT_ONLY:
        return True
    # 群聊：只处理 @我 的消息
    if MY_NAME_IN_GROUP and f'@{MY_NAME_IN_GROUP}' in text:
        return True
    if '@所有人' in text:
        return True
    return False


def make_reply_func(chat_name: str):
    """为每个聊天窗口生成专属的回复回调"""
    is_group = any(keyword in chat_name for keyword in ['群', 'Group'])

    def reply_func(new_message: str, contexts: list) -> str:
        sender = contexts[0] if contexts else '未知'

        # 过滤不需要处理的消息
        if not _should_reply(new_message, chat_name, is_group):
            return ''

        print(f'\n[{chat_name}] {sender}: {new_message[:60]}')

        # 检测文件消息
        file_path = None
        if _is_file_message(new_message):
            file_path = _save_and_get_path(new_message)
            if file_path:
                print(f'  [文件已保存] {file_path}')
            else:
                print(f'  [文件消息，未找到本地路径]')

        # 调用你的 Agent
        try:
            reply = my_agent(
                text=new_message,
                sender=sender,
                chat_name=chat_name,
                file_path=file_path,
            )
        except Exception as e:
            print(f'  [Agent 异常] {e}')
            reply = ''

        if reply:
            # 随机延时，模拟人工
            delay = random.uniform(*REPLY_DELAY)
            time.sleep(delay)
            print(f'  [回复] {reply[:60]}')

        return reply or ''

    return reply_func


def open_windows(targets: list) -> list:
    windows = []
    for i, name in enumerate(targets):
        close_main = (i == len(targets) - 1)
        try:
            win = Navigator.open_seperate_dialog_window(
                friend=name,
                window_minimize=False,
                close_weixin=close_main,
            )
            windows.append((name, win))
            print(f'[OK] 已打开: {name}')
            time.sleep(0.8)
        except Exception as e:
            print(f'[警告] 打开 "{name}" 失败: {e}')
    return windows


def run_one_round(windows: list):
    if not windows:
        return
    names    = [n for n, _ in windows]
    wins     = [w for _, w in windows]
    funcs    = [make_reply_func(n) for n in names]
    durations = [POLL_DURATION] * len(wins)

    with ThreadPoolExecutor(max_workers=len(wins)) as pool:
        results = list(pool.map(
            lambda args: AutoReply.auto_reply_to_friend(
                *args,
                close_dialog_window=False,
                save_file=True,
                save_media=True,
                target_folder=FILE_SAVE_DIR,
            ),
            zip(wins, durations, funcs),
        ))

    for name, result in zip(names, results):
        if result:
            print(f'[{name}] 本轮统计: {result}')


def _handle_contact_global(contact: str, main_win, last_replied: dict):
    """全局模式：处理某个联系人的最新消息并回复"""
    import win32clipboard, win32con
    import pyautogui
    try:
        dialog = Navigator.open_dialog_window(friend=contact, is_maximize=False)
        chat_list = dialog.child_window(**Lists.FriendChatList)
        input_edit = dialog.child_window(**Edits.InputEdit)

        if not chat_list.exists(timeout=0.5):
            return
        items = chat_list.children(control_type='ListItem')
        if not items:
            return

        last = items[-1]
        if last.class_name() != 'mmui::ChatTextItemView':
            return

        text = last.window_text()
        if last_replied.get(contact) == text:
            return
        if Tools.is_my_bubble(dialog, last, input_edit):
            last_replied[contact] = text
            return

        last_replied[contact] = text
        print(f'\n[{contact}]: {text[:60]}')

        try:
            reply = my_agent(text=text, sender=contact, chat_name=contact)
        except Exception as e:
            print(f'  [Agent 异常] {e}')
            return

        if not reply:
            return

        time.sleep(random.uniform(*REPLY_DELAY))
        win32clipboard.OpenClipboard()
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, reply)
        win32clipboard.CloseClipboard()
        input_edit.click_input()
        pyautogui.hotkey('ctrl', 'v')
        pyautogui.hotkey('alt', 's')
        print(f'  [回复] {reply[:60]}')
    except Exception as e:
        print(f'  [{contact}] 失败: {e}')


def global_monitor_main():
    """全局监听模式主循环"""
    print('正在打开微信主界面...')
    try:
        Navigator.open_weixin(is_maximize=False)
    except Exception as e:
        print(f'[警告] {e}，尝试继续...')
    print('全局监听启动，Ctrl+C 停止\n')

    last_replied = {}
    while True:
        try:
            # 每次扫描前重新获取窗口引用，避免 open_dialog_window 切换后状态错乱
            main_win = _get_wechat_main_win()
            new_msgs = scan_for_new_messages(main_window=main_win, close_weixin=False)
            for contact in new_msgs:
                _handle_contact_global(contact, main_win, last_replied)
        except KeyboardInterrupt:
            print('\n已停止。')
            break
        except Exception as e:
            print(f'[扫描异常] {e}')
        time.sleep(SCAN_INTERVAL)


def main():
    os.makedirs(FILE_SAVE_DIR, exist_ok=True)

    if GLOBAL_MODE:
        print('=' * 55)
        print(' 微信 Agent 机器人启动（全局监听模式）')
        print(f' 扫描间隔 : {SCAN_INTERVAL}s')
        print(f' 文件目录 : {FILE_SAVE_DIR}')
        print('=' * 55 + '\n')
        global_monitor_main()
        return

    print('=' * 55)
    print(' 微信 Agent 机器人启动')
    print(f' 监听目标 : {WATCH_TARGETS}')
    print(f' 群消息   : {"仅 @我" if GROUP_AT_ONLY else "全部处理"}')
    print(f' 文件目录 : {FILE_SAVE_DIR}')
    print('=' * 55)

    print('\n正在打开聊天窗口...')
    windows = open_windows(WATCH_TARGETS)
    if not windows:
        print('[错误] 没有成功打开任何窗口，请检查名称是否正确。')
        return

    print(f'\n开始监听，Ctrl+C 停止\n')
    round_num = 0
    while True:
        round_num += 1
        print(f'--- 第 {round_num} 轮 ---')
        try:
            run_one_round(windows)
        except KeyboardInterrupt:
            print('\n已停止。')
            break
        except Exception as e:
            print(f'[异常] {e}，重新打开窗口...')
            time.sleep(3)
            windows = open_windows(WATCH_TARGETS)
        time.sleep(1)


if __name__ == '__main__':
    main()
