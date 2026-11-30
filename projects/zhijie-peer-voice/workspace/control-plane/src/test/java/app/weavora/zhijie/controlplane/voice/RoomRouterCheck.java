package app.weavora.zhijie.controlplane.voice;

import java.util.*;
import static app.weavora.zhijie.controlplane.voice.RoomRouter.*;

/** 用受控快照测试生产规划器；不使用真实时钟或网络。 */
public final class RoomRouterCheck {
    static final long T = 10000;
    static final Policy POLICY = new Policy(40,1000,50000);
    final Map<String,Device> devices = new LinkedHashMap<>();
    final Map<Edge,Link> links = new HashMap<>();
    RoomRouterCheck(int n) {
        for (int i=0;i<n;i++) devices.put(id(i),new Device(6000,120,T));
    }
    static String id(int i) { return "p"+(char)('A'+i); }
    void connect(int a,int b) {
        links.put(new Edge(id(a),id(b)),new Link(6000,10,T));
        links.put(new Edge(id(b),id(a)),new Link(6000,10,T));
    }
    Plan route(Plan old) { return plan(devices,links,old,T,POLICY); }
    static void check(boolean ok,String msg) { if (!ok) throw new AssertionError(msg); }
    void inspect(Plan plan, boolean full) {
        check(!plan.budgetHit(),"unexpected computation limit");
        Map<String,Integer> up=new HashMap<>(), relay=new HashMap<>(); Map<Edge,Integer> traffic=new HashMap<>();
        for (var entry : plan.parents().entrySet()) {
            Flow f=entry.getKey(); String p=entry.getValue(); Edge e=new Edge(p,f.listener());
            check(devices.containsKey(p) && devices.containsKey(f.source()) && devices.containsKey(f.listener()),"membership");
            Link link=links.get(e); int used=traffic.merge(e,40,Integer::sum);
            check(link != null && used<=link.kbps() && T-link.observedAt()<=1000 && link.observedAt()<=T,"directed edge budget/freshness");
            check(up.merge(p,40,Integer::sum)<=devices.get(p).upKbps(),"uplink exceeded");
            if (!p.equals(f.source())) check(relay.merge(p,1,Integer::sum)<=Math.min(devices.get(p).forwardSlots(),devices.get(p).upKbps()/40-1),"forward budget exceeded");
            int depth=0; String at=f.listener();
            do { at=plan.parents().get(new Flow(f.source(),at)); check(at!=null && ++depth<=3,"orphan, cycle or excessive depth"); } while (!at.equals(f.source()));
        }
        if (full) check(plan.parents().size()==devices.size()*(devices.size()-1),"incomplete coverage");
    }
    static Set<String> relays(Plan p) {
        Set<String> result=new TreeSet<>(); p.parents().forEach((f,v)->{if(!f.source().equals(v))result.add(v);});return result;
    }
    static void main2() {
        var r=new RoomRouterCheck(2);r.connect(0,1);var p=r.route(Plan.empty());r.inspect(p,true);
        check(relays(p).isEmpty(),"two members should be direct");
        r.links.remove(new Edge(id(0),id(1)));var q=r.route(p);r.inspect(q,false);check(q.parents().size()==1,"no inferred reverse link");
        check(plan(r.devices,r.links,p,T+1001,POLICY).parents().isEmpty(),"expired observations used");
        check(plan(r.devices,r.links,p,T-1,POLICY).parents().isEmpty(),"future observations used");
        System.out.println("2 members: direct both ways; asymmetric, stale and future reports rejected");
    }
    static void main6() {
        var r=new RoomRouterCheck(6);for(int i=1;i<6;i++)r.connect(0,i);
        var p=r.route(Plan.empty());r.inspect(p,true);check(relays(p).equals(Set.of(id(0))),"one hub");
        var e=new Edge(id(0),id(2));r.links.put(e,new Link(40,10,T));
        var q=r.route(p);r.inspect(q,false);check(q.parents().size()<30,"shared link capacity");
        r.devices.put(id(0),new Device(80,120,T)); q=r.route(q);r.inspect(q,false);
        check(q.parents().values().stream().filter(id(0)::equals).count()<=2,"aggregate egress cap");
        r.devices.put(id(0),new Device(6000,-1,T));q=r.route(q);r.inspect(q,false);check(relays(q).isEmpty(),"unknown CPU");
        System.out.println("6 members: 30/30 paths, one hub; link, uplink and device limits enforced");
    }
    static void main12() {
        var r=new RoomRouterCheck(12);r.connect(0,6);
        for(int i=1;i<=5;i++){r.connect(0,i);r.connect(6,i+6);}
        var p=r.route(Plan.empty());r.inspect(p,true);check(relays(p).equals(Set.of(id(0),id(6))),"two hubs");
        var reversed=new TreeMap<String,Device>(Comparator.reverseOrder());reversed.putAll(r.devices);
        check(plan(reversed,r.links,Plan.empty(),T,POLICY).equals(p),"non-deterministic");
        r.links.put(new Edge(id(6),id(11)),new Link(6000,95,T));check(r.route(p).equals(p),"quality jitter churn");
        r.connect(0,11);r.links.remove(new Edge(id(6),id(11)));
        var repaired=r.route(p);r.inspect(repaired,true);
        for(var e:p.parents().entrySet()) if(!e.getKey().listener().equals(id(11))) check(e.getValue().equals(repaired.parents().get(e.getKey())),"unaffected edge moved");
        var limited=plan(r.devices,r.links,p,T,new Policy(40,1000,0));
        check(limited.budgetHit() && !limited.parents().containsValue("cloud"),"compute budget");
        limited.parents().forEach((f,parent)->check(parent.equals(repaired.parents().get(f)),"healthy edge lost"));
        check(limited.parents().size()==p.parents().size()-11,"wrong healthy edge count");
        r.devices.remove(id(6));var partial=r.route(repaired);r.inspect(partial,false);
        for(int a=0;a<6;a++) for(int b=0;b<6;b++) if(a!=b){Flow f=new Flow(id(a),id(b));check(partial.parents().get(f).equals(p.parents().get(f)),"healthy group changed");}
        System.out.println("12 members: 132/132 paths, two hubs; jitter stable, alternate repairs only affected listeners, departure isolated");
    }
    static void balance() {
        var r=new RoomRouterCheck(5);for(int i=1;i<=2;i++){r.connect(0,i);r.connect(i,3);r.connect(i,4);}
        r.devices.put(id(1),new Device(6000,1,T));r.devices.put(id(2),new Device(6000,3,T));
        var p=r.route(Plan.empty());r.inspect(p,false);
        check(id(2).equals(p.parents().get(new Flow(id(0),id(3)))),"prefer spare capacity for first indirect listener");
        System.out.println("competing hubs: selects lower projected utilization");
    }
    public static void main(String[] args) {main2();main6();main12();balance();}
}
