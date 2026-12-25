import ipaddress, re

class Validate():

    def id(self,id):
        result = re.fullmatch(r"[0-9]{1,3}",str(id))
        if not result: return False
        if int(id) < 0 or int(id) > 250: return False
        if str(int(id)) != str(id): return False
        return True

    def port(self,port):
        result = re.fullmatch(r"[0-9]{4,5}",str(port))
        if not result: return False
        if int(port) < 1024 or int(port) > 65535: return False
        return True

    def network(self,network):
        result = re.fullmatch(r"[A-Za-z]{3,6}",str(network))
        if not result: return False
        return True

    def linkType(self,linkType,config):
        result = re.fullmatch(r"[A-Za-z_]{5,15}",str(linkType))
        if not result: return False
        linkTypes = ["default","wgobfs","ipt_xor","amneziawg"]
        if not linkType in linkTypes: return False
        if not linkType in config['linkTypes']: return False
        return True

    def token(self,payload,tokens):
        if not "token" in payload: return False
        token = re.fullmatch(r"[A-Za-z0-9/.=+]{18,60}",str(payload['token']))
        if not token: return False
        if "network" in payload and payload["network"] == "peer":
            if payload['token'] not in tokens['peer']: return False
        else:
            if payload['token'] not in tokens['connect']: return False
        return True

    def interface(self,interface):
        if not re.fullmatch(r"[A-Za-z0-9]{3,50}",str(interface)): return False
        return True

    def publicKey(self,publicKey):
        if not isinstance(publicKey,str): return False
        if not re.fullmatch(r"[A-Za-z0-9+/]{43}=",publicKey): return False
        return True

    def xorKey(self,xorKey):
        if not isinstance(xorKey,str): return False
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}",xorKey): return False
        return True

    def protocol(self,protocol):
        allowedProtocols = ["ipv4","ipv6"]
        if not protocol in allowedProtocols: return False
        return True

    def validateConnectivity(self,connectivity):
        if "ipv4" not in connectivity or "ipv6" not in connectivity: return False
        try:
            if connectivity['ipv4']:
                ip_obj = ipaddress.ip_address(connectivity['ipv4'])
            if connectivity['ipv6']:
                ip_obj = ipaddress.ip_address(connectivity['ipv6'])
        except ValueError:
            return False
        return True

    def validatePublicKey(self,publicKey):
        if not re.fullmatch(r"^ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI[A-Za-z0-9+/]{43}(?: \S*)?\s*$",publicKey): return False
        return True

    def connect(self,payload,config):
        #validate client public key
        if not 'clientPublicKey' in payload or not self.publicKey(payload['clientPublicKey']):
            return 400,"Invalid public key"
        #validate id
        if not 'id' in payload or not self.id(payload['id']): 
            return 400,"Invalid ID"
        #validate port
        if "port" in payload and not self.port(payload['port']): 
            return 400,"Invalid Port"
        #validate network
        if "network" in payload and payload['network'] != "" and not self.network(payload['network']):
            return 400,"Invalid Network"
        #validate linkType
        if not "linkType" in payload or not self.linkType(payload['linkType'],config):
            return 400,"Invalid linkType"
        #validate connectivity
        if "connectivity" in payload and not self.validateConnectivity(payload['connectivity']):
            return 400,"Invalid connectivity data"
        #validate protocol
        if not "protocol" in payload or not self.protocol(payload['protocol']):
            return 400,"Invalid Protocol"
        #check if forward is in payload
        if not "forward" in payload and type(payload["forward"]) == bool:
            return 400,"Missing Forward"
        #prevent local connects
        if payload['id'] == config['id']:
            return 400,"Invalid Origin"
        return None,None