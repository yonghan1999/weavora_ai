package app.weavora.zhijie.controlplane.voice;

import java.util.*;

/** 单房间快照的纯规划器，不持有连接或访问数据库。时间均为控制面单调时钟毫秒。 */
public final class RoomRouter {
    private RoomRouter() {}

    // 上行已扣除游戏预留；每设备至少为自己的第一份语音预留一个副本。
    // forwardSlots 为设备按 CPU/音频处理余量可承载的转发副本数，不代表用户意愿。
    public record Device(int upKbps, int forwardSlots, long observedAt) {}
    public record Edge(String from, String to) {}
    // penalty 由两端质量观测归一化得到，越小越好；未确认的有向边不传入。
    public record Link(int kbps, int penalty, long observedAt) {}
    public record Flow(String source, String listener) {}
    // 每个 Flow 恰有零或一个上游；缺席表示不可达，不生成云路径。
    public record Plan(Map<Flow,String> parents, boolean budgetHit) {
        public Plan { parents = Map.copyOf(parents); }
        public static Plan empty() { return new Plan(Map.of(), false); }
    }
    public record Policy(int frameKbps, long maxAgeMs, int candidateBudget) {
        public Policy {
            if (frameKbps <= 0 || maxAgeMs <= 0 || candidateBudget < 0) throw new IllegalArgumentException("policy");
        }
    }

    public static Plan plan(Map<String,Device> members, Map<Edge,Link> links, Plan previous, long now, Policy policy) {
        if (members.size() > 12 || now < 0) throw new IllegalArgumentException("snapshot outside supported range");
        return new Round(members, links, now, policy).compute(previous);
    }

    private record Path(int depth, int worst) {}
    private record Choice(String parent, String child, Path path, int reach, double load) {
        private static final Comparator<Choice> ORDER = Comparator.comparingInt(Choice::reach).reversed()
                .thenComparingInt(c -> c.path.depth).thenComparingInt(c -> c.path.worst)
                .thenComparingDouble(Choice::load).thenComparing(Choice::parent).thenComparing(Choice::child);
    }

    private static final class Round {
        final Map<String,Device> members;
        final List<String> ids;
        final Map<Edge,Link> links;
        final Map<Flow,String> parents = new HashMap<>();
        final Map<Flow,Path> paths = new HashMap<>();
        final Map<String,Integer> outgoing = new HashMap<>(), forwarded = new HashMap<>();
        final Map<Edge,Integer> copies = new HashMap<>();
        final Policy policy;
        final long now;
        int remaining;

        Round(Map<String,Device> members, Map<Edge,Link> links, long now, Policy policy) {
            this.members = members; this.links = links; this.now = now; this.policy = policy;
            ids = members.keySet().stream().sorted().toList(); remaining = policy.candidateBudget;
            for (String s : ids) paths.put(new Flow(s,s), new Path(0,0));
        }
        boolean fresh(long sample) { return sample >= 0 && sample <= now && now - sample <= policy.maxAgeMs; }
        int slots(String id) {
            Device d = members.get(id);
            return fresh(d.observedAt) ? Math.max(0, d.upKbps / policy.frameKbps) : 0;
        }
        int relaySlots(String id) { return Math.min(slots(id)-1, members.get(id).forwardSlots); }
        Path extend(String s, String from, String to) {
            Path p = paths.get(new Flow(s,from));
            if (p == null || p.depth >= 3 || paths.containsKey(new Flow(s,to))) return null;
            if (outgoing.getOrDefault(from,0) >= slots(from) ||
                    (!s.equals(from) && forwarded.getOrDefault(from,0) >= relaySlots(from))) return null;
            Edge e = new Edge(from,to); Link link = links.get(e);
            if (link == null || !fresh(link.observedAt) || link.penalty < 0 ||
                    copies.getOrDefault(e,0) >= link.kbps / policy.frameKbps) return null;
            return new Path(p.depth+1, Math.max(p.worst,link.penalty));
        }
        void attach(String s, String from, String to, Path p) {
            Flow f = new Flow(s,to); parents.put(f,from); paths.put(f,p);
            outgoing.merge(from,1,Integer::sum); copies.merge(new Edge(from,to),1,Integer::sum);
            if (!s.equals(from)) forwarded.merge(from,1,Integer::sum);
        }
        // 当某个出口可能被占满时，优先接入还能覆盖其他听众的成员。
        int reach(String s, String child, Path p) {
            int left = Math.min(slots(child)-outgoing.getOrDefault(child,0), relaySlots(child)-forwarded.getOrDefault(child,0));
            if (p.depth == 3 || left <= 0) return 0;
            int count = 0;
            for (String to : ids) {
                if (child.equals(to) || paths.containsKey(new Flow(s,to))) continue;
                Edge e = new Edge(child,to); Link l = links.get(e);
                if (l != null && fresh(l.observedAt) && l.penalty >= 0 && copies.getOrDefault(e,0) < l.kbps/policy.frameKbps) count++;
            }
            return Math.min(left,count);
        }
        Plan compute(Plan previous) {
            // 先按深度恢复所有源的健康边，不能让新边抢占健康组的预算。
            for (int depth=1; depth<=3; depth++) for (String s : ids) for (String to : ids) {
                String from = previous.parents.get(new Flow(s,to));
                if (from == null) continue;
                Path p = extend(s,from,to);
                if (p != null && p.depth == depth) attach(s,from,to,p);
            }
            boolean changed;
            do {
                changed = false;
                for (String s : ids) {
                    Choice best = null;
                    for (String to : ids) {
                        if (paths.containsKey(new Flow(s,to))) continue;
                        for (String from : ids) {
                            if (remaining-- == 0) return new Plan(parents,true);
                            Path p = extend(s,from,to);
                            if (p == null) continue;
                            double load = (1.0 + outgoing.getOrDefault(from,0))/slots(from);
                            if (!s.equals(from)) load = Math.max(load,(1.0+forwarded.getOrDefault(from,0))/relaySlots(from));
                            Choice c = new Choice(from,to,p,reach(s,to,p),load);
                            if (best == null || Choice.ORDER.compare(c,best) < 0) best = c;
                        }
                    }
                    if (best != null) { attach(s,best.parent,best.child,best.path); changed = true; }
                }
            } while (changed);
            return new Plan(parents,false);
        }
    }
}
