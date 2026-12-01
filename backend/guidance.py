"""赛事官方改进方法论（摘自《成电BVR空战Agent挑战赛_入门介绍》）。

作为「策略对照提炼优点」与「改进策略生成」的底层逻辑，注入大模型 prompt，
确保进化方向听主办方的。
"""

IMPROVEMENT_METHODOLOGY = """【赛事官方改进方法论（底层逻辑，必须遵循）】

一、关键决策点：每个决策都要回答——① 队形与搜索（如何编队更早发现敌方）；② 占位（如何创造良好发射条件）；③ 发射（何时发射：结合距离、目标朝向、高度速度；谁打谁、单发还是齐射）；④ 制导（照射到导弹约 12 km 自导 Pitbull）；⑤ 规避（看来弹距离与能量、是否完成支援，决定先横切还是直接背离）；⑥ 重投（拉开距离、来弹失效后掉头，剩余弹量决定是否继续）。

二、优先级：越紧急越靠左——先保命（规避），再支援（制导），再进攻（发射/占位）。

三、复盘归因三层：感知（当时知道该知道的吗，如目标出了雷达框架角/探测距离）— 决策（规则选对了吗：阈值不合适、分支优先级错）— 执行（机动效果符合预期吗：方向/持续时间与设想不符）。

四、教训形式：每条改进写成「当 X 时，应该 Y」，直接对应一条行为树规则。

五、社区战术库「应该 Y」参考：
- 远射总打空 → 不在最大射程对机动目标开火；收近开火距离；加「目标迎头、正在接近」条件。
- 导弹飞一半丢了 → 射后稳定 Crank，支援到 Pitbull；发射后进支援分支，按时间/距离退出。
- 射后被还击打中 → 先定 MAR/DOR，Skate/Short Skate；加「必须走」条件且优先级放最左。
- 两架打同一个 → Sort：左/右、近/远分配，两机按约定选不同 target_select。
- 一直被逼防守 → 抢先手；首发逼机动再补第二发；更早接敌、更高更快；两发间隔节拍。
- 转冷后回不来 → Reset → Recommit（MRR）：拉开到阈值即掉头重新投入。
- 被两侧夹击 → 偏置接敌，用 direction/机动 2 偏置接近，不让两侧同时受威胁。

六、验证纪律：一次只改一个变量（一条规则或一个阈值）；本地 A/B 对照固定陪练（Grind/Wall/上一版自己）；看趋势不看单次；「改进不是多试几次，而是每一次都能归因」。

七、硬约束：只用标准库 + numpy；player.py 导出 Player（reset/step）；动作四字段齐全且在范围内（maneuver/direction/target_select/launch_select）；launch_select 只是申请；执红执蓝都能跑；代码异常 = 该局错误。"""


PLAYER_CONTRACT = """【提交接口契约（必须严格遵守，来自官方 player_guide.md）】
- 入口 player.py 必须能拿到 Player（class Player / 别名导出类 / 直接导出实例 / 工厂函数均可）。
- Player.reset(self, *, side, platforms, **kwargs)：每场调用一次；side 是 'red' 或 'blue'，platforms 形如 ['red_1','red_2']。
- Player.step(self, observation) -> dict：返回 {己方平台名: 动作}；平台名用 reset 收到的 platforms，不要写死红/蓝方名称。
- 动作四字段都用整数：maneuver（0-9）、direction（0 AUTO / 1 LEFT / 2 RIGHT）、target_select（0-10，本机 obs["targets"] 的 0 基索引）、launch_select（0/1，1 只是申请发射，约 3 帧后尝试，不保证成功；避免每步重复申请）。
- 观测读取用 .get() 并处理缺失：snap = observation.get(name) or {}；obs = snap.get("obs") or {}；me = obs.get("self") or {}；targets = obs.get("targets") or []；raw = obs.get("raw") or {}。上传校验用假观测，缺 raw/self.pos/name/info 等。
- 判断存活要兼容 agent_done 与 is_alive（raw 里平台消失时 is_alive 可能为 None）。
- 只用 numpy + Python 标准库；不要 import 平台内部 BasePlayer/app；不要依赖模块级状态跨局累积（每局 reset 重来）。
- 目标距离用 range_m（米）；发射判断参考距离、剩余弹量（missiles_left）、发射间隔。"""
