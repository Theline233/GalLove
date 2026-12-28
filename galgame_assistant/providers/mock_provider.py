from __future__ import annotations

import time

from ..models import AnalysisResult, ExtractedProfile, ReplyOption
from .base import BaseProvider


class MockProvider(BaseProvider):
    """Offline mock provider for instant UI testing and auto-fill preview."""

    name = "mock"
    display_name = "模拟演示"

    def __init__(self, delay_seconds: float = 0.35) -> None:
        self.delay_seconds = delay_seconds

    def generate_replies(self, prompt: str, image_path: str | None = None) -> AnalysisResult:
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)

        # Extract just the "当前消息/语境" section so profile keywords like "没事" don't falsely trigger.
        if "【当前消息/语境】" in prompt:
            tail = prompt.split("【当前消息/语境】", 1)[1]
            current_section = tail.split("【", 1)[0]
        else:
            current_section = prompt

        if any(k in current_section for k in ("没事", "随便", "哦", "哼", "生气", "算了")):
            return AnalysisResult(
                detected_her_message="她说“没事/随便”，语气明显冷了下来",
                mood="暗藏委屈",
                danger_level=72,
                subtext="嘴上说着没事，其实是在等你先软下来哄她一句，千万别真当真",
                options=[
                    ReplyOption(
                        style="温柔顺毛",
                        emoji="💖",
                        reply="不对呀，你一说没事我就知道你肯定委屈了，是我刚才没顾好你感受，过来让我抱一下好不好",
                        affection_delta=15,
                        risk="low",
                        reason="先点破委屈+主动揽责，最容易卸掉她的防备",
                    ),
                    ReplyOption(
                        style="幽默破冰",
                        emoji="🤡",
                        reply="警报警报，检测到宝宝情绪电量只剩5%，现在申请紧急空投一杯热奶茶加一个认错抱抱",
                        affection_delta=9,
                        risk="medium",
                        reason="轻度生气时好用，但如果她特别难过建议选第1条",
                    ),
                    ReplyOption(
                        style="认真倾听",
                        emoji="🫂",
                        reply="不想讲道理，我就在这听你说，刚刚是不是哪件事让你心里不舒服了",
                        affection_delta=12,
                        risk="low",
                        reason="给她安全表达的空间，不敷衍不逃避",
                    ),
                    ReplyOption(
                        style="直男避雷",
                        emoji="🧊",
                        reply="那行，你既然没事我就先去打游戏了",
                        affection_delta=-45,
                        risk="high",
                        reason="反面教材：顺着“没事”走开基本当场爆雷",
                    ),
                ],
            )

        if any(k in current_section for k in ("加班", "忙", "没时间", "迟到")):
            return AnalysisResult(
                detected_her_message="对方提到你太忙/加班，有点失落",
                mood="小小失落",
                danger_level=48,
                subtext="她其实理解你忙，只是希望你心里一直惦记着她并给个确定补偿",
                options=[
                    ReplyOption(
                        style="偏爱安抚",
                        emoji="💖",
                        reply="刚忙完抬头第一个就想找你，确实冷落我家宝宝了，明天晚上下班我直接去接你吃好吃的",
                        affection_delta=14,
                        risk="low",
                        reason="先表达惦记，再给明确的时间点补偿",
                    ),
                    ReplyOption(
                        style="撒娇求饶",
                        emoji="🥺",
                        reply="老板压榨我就算了，宝宝别也不要我呀，再给我半小时收尾就满血复活陪你",
                        affection_delta=10,
                        risk="low",
                        reason="把矛盾转成共同吐槽，顺带给出明确预期",
                    ),
                    ReplyOption(
                        style="行动弥补",
                        emoji="🎁",
                        reply="我现在忙得走不开，先给你点杯你爱喝的奶茶垫垫肚子，等我回去给你打视频",
                        affection_delta=12,
                        risk="low",
                        reason="实打实的小行动比空头承诺管用得多",
                    ),
                    ReplyOption(
                        style="直男避雷",
                        emoji="🧊",
                        reply="我加班也是为了赚钱啊，你别无理取闹行不行",
                        affection_delta=-50,
                        risk="high",
                        reason="反面教材：把委屈定性成无理取闹是大忌",
                    ),
                ],
            )

        return AnalysisResult(
            detected_her_message="日常闲聊 / 情绪偏温和" if not image_path else "已模拟读取截图语境（当前为演示模式）",
            mood="轻松撒娇",
            danger_level=22,
            subtext="现在氛围不错，接住她的情绪再顺手夸一句细节，好感度稳步上涨",
            options=[
                ReplyOption(
                    style="温柔偏爱",
                    emoji="💖",
                    reply="听你这么一说我也跟着开心起来了，晚点忙完第一时间来找你腻歪",
                    affection_delta=12,
                    risk="low",
                    reason="情绪同频+释放期待感，自然不腻歪",
                ),
                ReplyOption(
                    style="幽默互动",
                    emoji="✨",
                    reply="怎么会有这么可爱的人，刚看一眼消息嘴角就压不住了",
                    affection_delta=10,
                    risk="low",
                    reason="轻松夸奖，适合日常升温",
                ),
                ReplyOption(
                    style="自然接话",
                    emoji="🍜",
                    reply="那你今天最想吃点啥，我负责把晚上安排得明明白白",
                    affection_delta=8,
                    risk="low",
                    reason="把话题顺滑落到具体约定",
                ),
                ReplyOption(
                    style="敷衍避雷",
                    emoji="🧊",
                    reply="嗯嗯，挺好的",
                    affection_delta=-18,
                    risk="high",
                    reason="反面教材：过于敷衍，很容易把天聊死",
                ),
            ],
        )

    def extract_profile(self, prompt: str) -> ExtractedProfile:
        if self.delay_seconds > 0:
            time.sleep(self.delay_seconds)
        return ExtractedProfile(
            personality_summary="偏感性、注重小细节，有点小傲娇但哄起来很心软（演示数据，可切换 Codex/Claude 获取真实分析）。",
            communication_habits="开心时喜欢分享日常和发可爱表情，不开心时回复会突然变短、出现“嗯/哦/没事”。",
            effective_strategies="先认态度再讲细节，主动表达“我在惦记你”，配合小礼物或约好吃饭见效最快。",
            taboos="讨厌敷衍回“哦/行吧”、讨厌在情绪上头时听讲大道理。",
            my_speaking_style="短句为主，口语自然，习惯用轻松调侃缓解气氛，少打句号。",
            memories=[
                {"category": "习惯", "content": "委屈时会说“没事”，需要多问一句抱一抱"},
                {"category": "喜好", "content": "心情不好时喝杯喜欢的奶茶会好很多"},
                {"category": "雷区", "content": "最烦对方一上来就讲逻辑、反驳自己"},
            ],
        )
