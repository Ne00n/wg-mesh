import ipaddress, time, re

class Templator:

    def genAmnezia(self,wgPrefix,interface,amnezia):
        if not isinstance(amnezia,dict) or not amnezia: return ""
        options = f"sudo {wgPrefix} set {interface}"
        for key, value in amnezia.items():
            if not re.fullmatch(r"[A-Za-z0-9_]{1,15}",str(key)): return ""
            if not re.fullmatch(r"[0-9]{1,10}",str(value)): return ""
            options += f" {key} {value}"
        return options

    def genServer(self,interface,config,payload,freeSubnet,freeSubnetv6,serverPort,wgobfsSharedKey=""):
        clientPublicKey,linkType,connectivity = payload['clientPublicKey'],payload['linkType'],payload['connectivity']
        wgobfs,mtu = "",1412
        amneziawg = ""
        wgPrefix = "awg" if linkType == "amneziawg" or linkType == "awg" else "wg"
        if wgPrefix == "awg" and "amneziawg" in payload:
            amneziawg = self.genAmnezia(wgPrefix,interface,payload['amneziawg'])
        wgProtocol = "amneziawg" if wgPrefix == "awg" else "wireguard"
        if linkType == "wgobfs": wgobfs += f"sudo iptables -t mangle -I INPUT -p udp -m udp --dport {serverPort} -j WGOBFS --key {wgobfsSharedKey} --unobfs;\n"
        if linkType == "wgobfs": wgobfs += f"sudo iptables -t mangle -I OUTPUT -p udp -m udp --sport {serverPort} -j WGOBFS --key {wgobfsSharedKey} --obfs;\n"
        if linkType == "ipt_xor" and not "v6" in interface: wgobfs += f'sudo iptables -t mangle -I OUTPUT -p udp -d {connectivity["ipv4"]} -j XOR --keys "{wgobfsSharedKey}";\n'
        if linkType == "ipt_xor" and not "v6" in interface: wgobfs += f'sudo iptables -t mangle -I INPUT -p udp -s {connectivity["ipv4"]} -j XOR --keys "{wgobfsSharedKey}";\n'
        wgobfsReverse = wgobfs.replace("mangle -I","mangle -D")
        template = f'''#!/bin/bash
if [ "$1" == "up" ];  then
    {wgobfs}
    sudo ip link add dev {interface} type {wgProtocol}
    sudo ip address add dev {interface} {freeSubnet}
    sudo ip -6 address add dev {interface} {freeSubnetv6}
    sudo {wgPrefix} set {interface} listen-port {serverPort} private-key /opt/wg-mesh/links/{interface}.key peer {clientPublicKey} preshared-key /opt/wg-mesh/links/{interface}.pre allowed-ips 0.0.0.0/0,::0/0
    {amneziawg}
    sudo ip link set {interface} mtu {mtu}
    sudo ip link set up dev {interface}
else
    {wgobfsReverse}
    sudo ip link delete dev {interface}
fi'''
        return template

    def genExternalClient(self,config,serverIP,clientIP,clientIPv6,clientPrivateKey,publicKeyServer,preSharedKey,freePort):
        template = f'''
[Interface]
PrivateKey = {clientPrivateKey}
Address = {clientIP}, {clientIPv6}
#Table = off
MTU = 1412
[Peer]
PublicKey = {publicKeyServer}
PresharedKey = {preSharedKey}
AllowedIPs = {serverIP}/32, {config['subnet']}
#AllowedIPs = 0.0.0.0/0
Endpoint = {config['connectivity']['ipv4']}:{freePort}
#Endpoint = {config['connectivity']['ipv6']}:{freePort}
PersistentKeepalive = 20
        '''
        return template

    def genClient(self,interface,config,resp,serverIPExternal,linkType="default"):
        serverID,freeSubnet,freeSubnetv6,serverPort,serverPublicKey,wgobfsSharedKey = resp['id'],resp['freeSubnet'],resp['freeSubnetv6'],resp['freePort'],resp['publicKeyServer'],resp['wgobfsSharedKey']
        wgobfs,mtu = "",1412
        amneziawg = ""
        wgPrefix = "awg" if linkType == "amneziawg" or linkType == "awg" else "wg"
        if wgPrefix == "awg" and "amneziawg" in resp:
            amneziawg = self.genAmnezia(wgPrefix,interface,resp['amneziawg'])
        wgProtocol = "amneziawg" if wgPrefix == "awg" else "wireguard"
        if linkType == "wgobfs": wgobfs += f"sudo iptables -t mangle -I INPUT -p udp -m udp --sport {serverPort} -j WGOBFS --key {wgobfsSharedKey} --unobfs;\n"
        if linkType == "wgobfs": wgobfs += f"sudo iptables -t mangle -I OUTPUT -p udp -m udp --dport {serverPort} -j WGOBFS --key {wgobfsSharedKey} --obfs;\n"
        if linkType == "ipt_xor" and not "v6" in interface: wgobfs += f'sudo iptables -t mangle -I OUTPUT -p udp -d {serverIPExternal} -j XOR --keys "{wgobfsSharedKey}";\n'
        if linkType == "ipt_xor" and not "v6" in interface: wgobfs += f'sudo iptables -t mangle -I INPUT -p udp -s {serverIPExternal} -j XOR --keys "{wgobfsSharedKey}";\n'
        wgobfsReverse = wgobfs.replace("mangle -I","mangle -D")
        template = f'''#!/bin/bash
if [ "$1" == "up" ];  then
    {wgobfs}
    sudo ip link add dev {interface} type {wgProtocol}
    sudo ip address add dev {interface} {freeSubnet}
    sudo ip -6 address add dev {interface} {freeSubnetv6}
    sudo {wgPrefix} set {interface} private-key /opt/wg-mesh/links/{interface}.key peer {serverPublicKey} preshared-key /opt/wg-mesh/links/{interface}.pre allowed-ips 0.0.0.0/0,::0/0 endpoint {serverIPExternal}:{serverPort}
    {amneziawg}
    sudo ip link set {interface} mtu {mtu}
    sudo ip link set up dev {interface}
else
    {wgobfsReverse}
    sudo ip link delete dev {interface}
fi'''
        return template

    def getNodeVXLAN(self,config):
        vxlanSubnet = ipaddress.ip_network(config['subnetVXLAN'])
        for index,host in enumerate(list(vxlanSubnet.hosts()),start=1):
            #if /23 is used, override 0 to 1 since the VXLAN can't use a zero, 1 can't be used anyway since blocked by collision detection
            if index == int(config['id']) or (int(config['id']) == 0 and index == 1): return f"{str(host)}/24"

    def genForward(self,destination,local,port=51820):
        template = f'''#!/bin/bash
if [ "$1" == "up" ];  then
    sudo iptables -t nat -A PREROUTING -p udp --dport {port} -j DNAT --to-destination {destination}:{port}
    sudo iptables -t nat -A POSTROUTING -p udp -d {destination} --dport {port} -j SNAT --to-source {local}
    sudo iptables -A FORWARD -p udp --dport {port} -d {destination} -j ACCEPT
else
    sudo iptables -t nat -D PREROUTING -p udp --dport {port} -j DNAT --to-destination {destination}:{port}
    sudo iptables -t nat -D POSTROUTING -p udp -d {destination} --dport {port} -j SNAT --to-source {local}
    sudo iptables -D FORWARD -p udp --dport {port} -d {destination} -j ACCEPT
fi      '''
        return template

    def genDummy(self,config,connectivity):
        serverID = int(config['id'])
        serverID += config['vxlanOffset']
        vxlanID = config['subnetVXLAN'].split(".")[2]
        prefix = ".".join(config['subnet'].split(".")[:2])
        masquerade, clampMtu, leakPrevention = "","",""
        if config['iptables']['clampMtu']: clampMtu = "iptables -I FORWARD -p tcp --tcp-flags SYN,RST SYN -j TCPMSS --clamp-mss-to-pmtu"
        if connectivity['ipv4']: masquerade += "sudo iptables -t nat -A POSTROUTING -o $(ip route show default | awk '/default/ {{print $5}}' | tail -1) -j MASQUERADE;\n"
        if connectivity['ipv6']: masquerade += "sudo ip6tables -t nat -A POSTROUTING -o $(ip -6 route show default | awk '/default/ {{print $5}}' | tail -1) -j MASQUERADE;\n"
        if connectivity['ipv4'] and config['iptables']['leakPrevention']: leakPrevention = f"sudo iptables -A OUTPUT -o $(ip route show default | awk '/default/ {{print $5}}' | tail -1) -d {prefix}.0.0/16 -j DROP"
        masqueradeReverse = masquerade.replace("-A POSTROUTING","-D POSTROUTING")
        template = f'''#!/bin/bash
if [ "$1" == "up" ];  then
    {masquerade}
    sudo ip addr add {prefix}.{serverID}.1/30 dev lo;
    sudo ip -6 addr add fd10:0:{serverID}::1/48 dev lo;
    sudo ip link add vxlan1 type vxlan id 1 dstport 1789 local {prefix}.{serverID}.1;
    sudo ip -6 link add vxlan1v6 type vxlan id 2 dstport 1790 local fd10:0:{serverID}::1;
    sudo ip link set vxlan1 up; sudo ip -6 link set vxlan1v6 up;
    sudo ip addr add {self.getNodeVXLAN(config)} dev vxlan1;
    sudo ip -6 addr add fd10:{vxlanID}::{serverID}/64 dev vxlan1v6;
    {leakPrevention}
    {clampMtu}
else
    {masqueradeReverse}
    sudo ip addr del {prefix}.{serverID}.1/30 dev lo;
    sudo ip -6 addr del fd10:0:{serverID}::1/48 dev lo;
    sudo ip link delete vxlan1; sudo ip -6 link delete vxlan1v6;
fi'''
        return template

    def genBGPPeer(self,subnetPrefix,peer):
        export = f"{subnetPrefix}.0.0/16"
        return '''
protocol bgp '''+peer["nic"]+''' {
        ipv4 {
                preference 175;
                import all;
                export where net ~ [ '''+export+''' ];
        };
        local as '''+"".join(peer["origin"].split(".")[2:])+''';
        neighbor '''+peer["target"]+''' as '''+"".join(peer["target"].split(".")[2:])+''';
}
        '''

    def genInterfaceOSPF(self,data,config,ospfType=2):
        nic = data['nic']
        template = f'\n\t\tinterface "{nic}" {{' 
        template += '\n\t\t\tstub;' if "peer" in data ['nic'] else '\n\t\t\ttype ptmp;'
        if ospfType == 2 and not "peer" in data['nic']: template += f"\n\t\t\tneighbors {{ {data['target']}; }};"
        template += f"\n\t\t\thello {config['bird']['hello']};"
        template += f"\n\t\t\tcost {data['cost']};\n\t\t}};"
        return template

    def genBird(self,latency,peers,config):
        isRouter = "yes" if config['bird']['client'] else "no"
        importFilter = "accept" if config['bird']['importAll'] else "reject"
        subnetPrefix = ".".join(config['subnet'].split(".")[:2])
        routerID = f"{subnetPrefix}.{config['id']}.1"
        logLevels = f"{config['bird']['loglevel']}"
        template = f'''
log "/etc/bird/bird.log" {logLevels};
router id {routerID}; #generated {int(time.time())}
protocol device {{
    scan time 10;
}}
'''
        localPTP = []
        for row in latency: localPTP.append(row['target']+"/32-")
        template += f"""
function avoid_local_ptp() {{
    ### Avoid fucking around with direct peers
    return net ~ [ {','.join(localPTP)} ];
}}
"""
        template += f'''
protocol direct {{
    ipv4;
    ipv6;
    interface "lo";
    interface "tunnel*";
}}

protocol static {{
    ipv4;
    route {subnetPrefix}.0.0/16 unreachable;
    include "static.conf";
}}

include "bgp.conf";
'''

        #BGP Peers
        for peer in peers:
            template += self.genBGPPeer(subnetPrefix,peer)
        template += f"""
protocol kernel {{
    ipv4 {{
        export filter {{
            krt_prefsrc = {routerID};
            if avoid_local_ptp() then reject;
            accept;
        }};
    }};
}}

protocol kernel {{
    ipv6 {{ export all; }};
}}
"""
        if config['bird']['ospfv2']:
            template += "\n\nfilter export_OSPF {\n\tif source ~ [ RTS_DEVICE, RTS_STATIC ] then accept;"
            for peerSubnet in config['AllowedPeers']:
                template += f"\n\tif net ~ [ {peerSubnet} ] then accept;" 
            template += "\n\treject;\n}"
            template += "\n\nfilter import_OSPF {\n\t if net ~ [ 10.0.0.0/8+, 172.16.0.0/12+, 192.168.0.0/16+ ] then accept;\n"
            template += "\n\n"+importFilter+";\n}"
            template += f"\n\nprotocol ospf {{\n\ttick {config['bird']['tick']};\n\tgraceful restart no;\n\tstub router {isRouter};"
            template += f"\n\tipv4 {{\n\t\timport filter import_OSPF;\n\t\texport filter export_OSPF;\n\t}};"
            template += f"\n\tarea 0 {{"
            for row in latency:
                template += self.genInterfaceOSPF(row,config)
            template += "\n\t};"
            template += "\n}"

        if config['bird']['ospfv3']:
            template += f"\n\nfilter export_OSPFv3 {{\n\tif (net.len > 48) then reject;\n\tif source ~ [ RTS_DEVICE, RTS_STATIC ] then accept;\n\treject;\n}}"
            template += f"\n\nprotocol ospf v3 {{\n\ttick {config['bird']['tick']};\n\tgraceful restart no;\n\tstub router {isRouter};"
            template += f"\n\tipv6 {{\n\t\texport filter export_OSPFv3;\n\t}};"
            template += f"\n\tarea 0 {{"
            for row in latency:
                template += self.genInterfaceOSPF(row,config,3)
            template += "\n\t};"
            template += "\n}\n"
        
        return template
