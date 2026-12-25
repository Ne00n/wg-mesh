import subprocess, ipaddress, requests, netaddr, shutil, time, json, uuid, jwt, re, os
from ipaddress import ip_network
from decimal import Decimal

class Base:

    def __init__(self):
        self.fpingMatch = re.compile(r"([0-9\.:a-z]+).*?([0-9]+.[0-9]+|timed out).*?([0-9]+)% loss")
        self.fpingUnreachable = re.compile(r"ICMP Host Unreachable from [0-9.]+ for ICMP Echo sent to ([0-9.]+)")
    
    def cmd(self,cmd,timeout=None):
        try:
            p = subprocess.run(cmd, stdin=None, stdout=subprocess.PIPE, stderr=subprocess.PIPE, shell=True, timeout=timeout)
            return [p.stdout.decode('utf-8'),p.stderr.decode('utf-8')]
        except:
            return ["",""]

    def sameNetwork(self,origin,target):
        o = ip_network(origin, strict = False).network_address
        t = ip_network(target, strict = False).network_address
        return o == t

    def getRemote(self,config,subnetPrefixSplitted):
        parsed = re.findall(f'(({subnetPrefixSplitted[0]}\.{subnetPrefixSplitted[1]}\.[0-9]+\.)([0-9]+)\/31)',config, re.MULTILINE)[0]
        lastOctet = int(parsed[2])
        return parsed,f"{parsed[1]}{lastOctet-1}" if self.sameNetwork(f"{parsed[1]}{lastOctet-1}",parsed[0]) else f"{parsed[1]}{lastOctet+1}"

    def readFile(self,file,isJson=False):
        if file.endswith(".json"): isJson = True
        if os.path.isfile(file):
            try:
                if isJson:
                    with open(file) as handle: return json.loads(handle.read())
                else:
                    with open(file, 'r') as file: return file.read()
            except Exception as e:
                return {} if isJson else ""
        else:
            return {} if isJson else ""

    def saveFile(self,data,path,isJson=False):
        #Prevent file corruption
        total, used, free = shutil.disk_usage("/")
        usagePercent = (used / total) * 100
        if usagePercent >= 98: return False
        try:
            if isJson or path.endswith(".json"):
                with open(path, 'w') as f: json.dump(data, f, indent=4)
            else:
                with open(path, 'w') as file: file.write(data)
        except Exception as e:
            return False
        return True

    def resolve(self,ip,range,netmask):
        rangeDecimal = int(netaddr.IPAddress(range))
        ipDecimal = int(netaddr.IPAddress(ip))
        wildcardDecimal = pow( 2, ( 32 - int(netmask) ) ) - 1
        netmaskDecimal = ~ wildcardDecimal
        return ( ( ipDecimal & netmaskDecimal ) == ( rangeDecimal & netmaskDecimal ) )

    def filter(self,entry):
        ignoreNetworks = ["tunnel","forward"]
        if any(network in entry for network in ignoreNetworks): return False
        return True

    def getAvrg(self,pings):
        result,actual = 0,0
        if not pings: return 65534
        for ping in pings:
            result += Decimal(ping)
            actual += 1
        #do not return 0, never, ever
        if result == 0: return 65534
        #make sure its not below one
        if result < 1: result = 1
        result =  Decimal(result / actual)
        return result

    def fping(self,ips,pings=3):
        fping = f"fping -c {pings} "
        fping += " ".join(ips)
        result = self.cmd(fping)
        latency, parsed = {}, []
        for ip in ips: latency[ip] = []
        for row in result[0].splitlines(): parsed.append(re.findall(self.fpingMatch,row))
        if not parsed: return latency
        for row in parsed:
            for ip,ms,loss in row:
                if ms == "timed out": continue
                latency[ip].append(ms)
        return latency

    def iperf(self,target):
        iperf = f"iperf3 -c {target}"
        result = self.cmd(iperf)[0]
        parsed = re.findall("([0-9]+) Mbits\/sec.*?sender",result, re.MULTILINE)
        if not parsed: return 0
        return parsed[0]

    def call(self,url,payload={},method="POST",headers={},max=5):
        allowedCodes, crashed = [200,412,451], False
        for run in range(1,max):
            try:
                if method == "POST":
                    req = requests.post(url, json=payload, timeout=(5,5))
                elif method == "GET":
                    req = requests.get(url, headers=headers, timeout=(5,5))
                else:
                    req = requests.patch(url, json=payload, timeout=(5,5))
                if req.status_code in allowedCodes: 
                    return True,req
                else:
                    return False,req
            except Exception as ex:
                crashed = True
                pass
            if run == 4 and not crashed:
                return False,req
            elif run == 4:
                return False,None
            time.sleep(2)

    def notify(self,server,title,message,priority=5):
        payload = {'title':title, 'message':message, 'priority':priority}
        success, req = self.call(server,payload,"POST")
        if success: return True

    def formatTable(self,list):
        longest,response = {},""
        for row in list:
            elements = row.split("\t")
            for index, entry in enumerate(elements):
                if not index in longest: longest[index] = 0
                if len(entry) > longest[index]: longest[index] = len(entry)
        for i, row in enumerate(list):
            elements = row.split("\t")
            for index, entry in enumerate(elements):
                if len(entry) < longest[index]:
                    diff = longest[index] - len(entry)
                    while len(entry) < longest[index]:
                        entry += " "
                response += f"{entry}" if response.endswith("\n") or response == "" else f" {entry}"
            if i < len(list) -1: response += "\n"
        return response

    def splitTo24(self,subnet):
        network = ipaddress.ip_network(subnet)
        return [str(subnet) for subnet in network.subnets(new_prefix=24)]

    def getIPs(self,subnet):
        network = ipaddress.ip_network(subnet)
        return [str(ip) for ip in network]

    def aggregate(self,subnets):
        return [str(net) for net in ipaddress.collapse_addresses(subnets)]

    def processSubnet(self,data):
        results = []
        ips = self.getIPs(data['subnet'])
        targets = [ips[i] for i in data['pingable'] if i < len(ips)]

        for i in range(0, len(targets), 10):
            batch = targets[i:i+10]
            result = self.fping(batch)
            if not result: continue
            for subnet, details in result.items():
                avg = self.getAvrg(details)
                #results.append([subnet.split(".")[-1],int(avg)])
                #ignore high/dead ones
                if int(avg) > 1000: continue
                results.append(int(avg))
            if not "any" in data['details']['settings']: break
        return {data['subnet']:results}

    def isCached(self,path,hours=48):
        if not os.path.isfile(path): return False
        fileCreation = os.path.getmtime(path)
        fileAge = time.time() - fileCreation
        return fileAge > (3600 * hours)

    def encodeMessage(self,privateKey,payload={},targetIDs=[]):
        payload['jti'] = str(uuid.uuid4())
        payload['nbf'] = int(time.time() - 60)
        payload['exp'] = int(time.time() + 60)
        payload['aud'] = targetIDs
        return jwt.encode(payload, privateKey, algorithm="EdDSA")

    def decodeMessage(self,publicKey,payload,targetID):
        try:
            return jwt.decode(payload, publicKey, audience=targetID, algorithms=["EdDSA"])
        except:
            return False