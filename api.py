import ipaddress, threading, socket, logging, string, secrets, json, time, os, re
from bottle import HTTPResponse, route, run, request, template, abort
from logging.handlers import RotatingFileHandler
from Class.wireguard import Wireguard
from Class.templator import Templator
from Class.validate import Validate
from Class.network import Network
from threading import Thread
from random import randint
from pathlib import Path

connectMutex = threading.Lock()
updateMutex = threading.Lock()
doWeContinueMutex = threading.Lock()
folder = os.path.dirname(os.path.realpath(__file__))
#wireguard
wg = Wireguard(folder)
config = wg.getConfig()
#network
net = Network(config)
#validation
validate = Validate()
#pull subnetPrefix
subnetPrefix = ".".join(config['subnet'].split(".")[:2])
#templator
templator = Templator()
#logging
level = config['loglevel']
levels = {'critical': logging.CRITICAL,'error': logging.ERROR,'warning': logging.WARNING,'info': logging.INFO,'debug': logging.DEBUG}
stream_handler = logging.StreamHandler()
stream_handler.setLevel(levels[level])
logging.basicConfig(format='%(asctime)s %(levelname)s %(message)s',datefmt='%d.%m.%Y %H:%M:%S',level=levels[level],handlers=[RotatingFileHandler(maxBytes=10000000,backupCount=5,filename=f"{folder}/logs/api.log"),stream_handler])
requests = {}
#token
tokens = {"connect":[],"peer":[]}
for i in range(3):
    token = "TOK" + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(32))
    logging.debug(f"Adding connect token {token}")
    tokens['connect'].append(token)
for i in range(3):
    token = "TOK" + ''.join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(32))
    logging.debug(f"Adding peer token {token}")
    tokens['peer'].append(token)
try:
    wg.saveFile(tokens,f"{folder}/tokens.json")
except:
    logging.warning("Failed to write token file")

def doWeContinue(requestIP,endpoint,multiplier=1):
    with doWeContinueMutex:
        if not requestIP in requests: requests[requestIP] = {"connectivity":[],"connect":[],"update":[],"disconnect":[]}
        requests[requestIP][endpoint].append(int(time.time()) + (30 * multiplier))
        if endpoint in requests[requestIP]:
            for entry in list(requests[requestIP][endpoint]):
                if time.time() > entry: requests[requestIP][endpoint].remove(entry)
        if len(requests[requestIP][endpoint]) > 2: return False
        return True

def terminateLink(folder,interface,wait=True):
    wg = Wireguard(folder)
    if wait: time.sleep(2)
    wg.setInterface(interface,"down")
    wg.cleanInterface(interface)
    return

def getReqIP():
    reqIP = request.environ.get('REMOTE_ADDR')
    if request.environ.get('HTTP_X_REAL_IP') and request.environ.get('REMOTE_ADDR') == "127.0.0.1": reqIP = request.environ.get('HTTP_X_REAL_IP')
    logging.debug(f"{reqIP} connecting")
    if ipaddress.ip_address(reqIP).version == 6 and ipaddress.IPv6Address(reqIP).ipv4_mapped: return ipaddress.IPv6Address(reqIP).ipv4_mapped
    return reqIP

def getInternal(requestIP):
    try:
        return ipaddress.ip_address(requestIP) in ipaddress.ip_network(config['subnet'])
    except:
        return False

@route(f'{config["secret"]}/connectivity',method='POST')
def index():
    if request.content_length > 1000: abort(413)
    requestIP = getReqIP()
    shallWeContinue = doWeContinue(requestIP,"connectivity")
    if not shallWeContinue:
        logging.info(f"{requestIP} blocked due to rate limit.")
        abort(429)
    isInternal = getInternal(requestIP)
    payload = json.load(request.body)
    #validate token
    if not isInternal and not validate.token(payload,tokens): 
        logging.info(f"Invalid Token from {requestIP}")
        doWeContinue(requestIP,"connectivity",10)
        return HTTPResponse(status=401, body="Invalid Token")
    #keys
    if "publicKey" in payload and not os.path.isfile(f"{folder}/keys/{payload['id']}.pub") and validate.validatePublicKey(payload['publicKey']):
        wg.saveFile(payload['publicKey'],f"{folder}/keys/{payload['id']}.pub")
    geo = config['geo'] if "geo" in config else {}
    return HTTPResponse(status=200, body={'connectivity':config['connectivity'],'geo':geo,'linkTypes':config['linkTypes'],'subnetPrefix':subnetPrefix})

@route(f'{config["secret"]}/connect', method='POST')
def index():
    if request.content_length > 1000: abort(413)
    requestIP = getReqIP()
    isInternal = getInternal(requestIP)
    shallWeContinue = doWeContinue(requestIP,"connect")
    if not shallWeContinue:
        logging.info(f"{requestIP} blocked due to rate limit.")
        abort(429)
    payload = json.load(request.body)
    #validate token
    if not isInternal and not validate.token(payload,tokens): 
        logging.info(f"Invalid Token from {requestIP}")
        doWeContinue(requestIP,"connect",10)
        return HTTPResponse(status=401, body="Invalid Token")
    #validate payload
    status, body = validate.connect(payload,config)
    if status: 
        logging.info(f"{body} from {requestIP}")
        return HTTPResponse(status=status, body=body)
    #defaults
    if not "connectivity" in payload: payload['connectivity'] = {"ipv4":"","ipv6":""}
    if not "network" in payload: payload['network'] = ""
    if not "initial" in payload: payload['initial'] = False
    payload['basePort'] = config['basePort'] if not "port" in payload else payload['port']
    subnetSplitted,subnetPrefix = net.subnetSwitch(payload['network'])
    #initial
    if payload['initial']:
        routes = wg.cmd("birdc show route")[0]
        subnetPrefixSplitted = net.getSubnetOctet(payload['network'])
        targets = re.findall(f"({subnetPrefixSplitted[0]}\.{subnetPrefixSplitted[1]}\.[0-9]+\.0\/30)",routes, re.MULTILINE)
        if f"{subnetPrefix}.{payload['id']}.0/30" in targets or (subnetPrefix == "10.0" and f"{subnetPrefix}.{int(payload['id'])+1}.0/30" in targets): 
            logging.info(f"ID Collision from {requestIP}")
            return HTTPResponse(status=416, body="Collision")
    #generate interface name
    if payload['forward']: payload['network'] = "fw"
    interfaceType = "v6" if payload['protocol'] == "ipv6" else ""
    interface = wg.getInterface(payload['id'],interfaceType,payload['network'])
    #connectivity blacklist check
    if "connectivity" in payload and "blacklist" in payload['connectivity'] and "geo" in config and "countryCode" in config['geo']:
        if config['geo']['countryCode'] in payload['connectivity']['blacklist']:
            return HTTPResponse(status=451,body="Country blacklisted")
    #block any other requests to prevent issues regarding port and ip assignment
    with connectMutex:
        #check if interface exists
        if os.path.isfile(f"{folder}/links/{interface}.sh"):
            logging.info(f"Link already exists, {requestIP}")
            return HTTPResponse(status=412, body="Link already exists")
        #generate new key pair
        privateKeyServer, publicKeyServer = wg.genKeys()
        preSharedKey = wg.genPreShared()
        wgobfsSharedKey = secrets.token_urlsafe(24)
        #switch to peer subnet if required
        isPeer = True if payload['network'] == "peer" else False
        #load configs
        configs = wg.getConfigs(False)
        freeSubnet,freeSubnetv6,freePort = wg.minimal(configs,payload['basePort'],isPeer)
        if not freeSubnet or not freeSubnetv6:
            logging.info(f"Unable to allocate subnet for {requestIP}")
            return HTTPResponse(status=500, body="Unable to allocate subnet.")
        #amneziawg
        amneziaConfig = wg.genAmneziaConfig()
        #check if amnezia is requested but also if we are using vanilla amnezia or with modded config
        if payload['linkType'] == "amneziawg" and config['linkSettings']['awgGen'] and amneziaConfig:
            payload["amneziawg"] = amneziaConfig
            configAsString = ''.join(f"{k}:{v}," for k, v in amneziaConfig.items())
            logging.info(f"Used config for amneziawg: {configAsString}")
        #generate wireguard config
        serverConfig = templator.genServer(interface,config,payload,freeSubnet,freeSubnetv6,freePort,wgobfsSharedKey)
        #save
        logging.debug(f"Creating wireguard link {interface}")
        wg.saveFile(privateKeyServer,f"{folder}/links/{interface}.key")
        wg.saveFile(preSharedKey,f"{folder}/links/{interface}.pre")
        wg.saveFile(serverConfig,f"{folder}/links/{interface}.sh")
        remotePublic = payload['connectivity']['ipv6'] if "v6" in interface else payload['connectivity']['ipv4']
        linkConfig = {'remote':f"{subnetPrefix}.{payload['id']}.1",'remotePublic':remotePublic.replace("[","").replace("]",""),"linkType":payload['linkType'],"mtu":1412}
        wg.saveFile(linkConfig,f"{folder}/links/{interface}.json")
        logging.debug(f"{interface} up")
        wg.setInterface(interface,"up")
    logging.info(f"{interface} created for {requestIP}")
    response = {"publicKeyServer":publicKeyServer,'preSharedKey':preSharedKey,'wgobfsSharedKey':wgobfsSharedKey,'id':config['id'],'networkID':config['networkID']
    ,'freeSubnet':wg.Network.getHost(freeSubnet),"freeSubnetv6":wg.Network.getHost(freeSubnetv6,"127"),'freePort':freePort,'connectivity':config['connectivity']}
    #append config if amneziawg
    if payload['linkType'] == "amneziawg" and config['linkSettings']['awgGen'] and amneziaConfig: response["amneziawg"] = payload['amneziawg']
    return HTTPResponse(status=200, body=response)

@route(f'{config["secret"]}/update', method='PATCH')
def index():
    if request.content_length > 1000: abort(413)
    #is available
    if not config['modules']['update']:
        return HTTPResponse(status=400, body="Bad Request")
    #grab IP
    requestIP = getReqIP()
    shallWeContinue = doWeContinue(requestIP,"update")
    if not shallWeContinue:
        logging.info(f"{requestIP} blocked due to rate limit.")
        abort(429)
    payload = json.load(request.body)
    #validate interface name
    if "interface" in payload and not validate.interface(payload['interface']):
        logging.info(f"Missing or invalid interface from {requestIP}")
        return HTTPResponse(status=400, body="Invalid Interface")
    #validate the fields that are written into the link script
    if "port" in payload and not validate.port(payload['port']):
        logging.info(f"Invalid port from {requestIP}")
        return HTTPResponse(status=400, body="Invalid Port")
    if "xorKey" in payload and not validate.xorKey(payload['xorKey']):
        logging.info(f"Invalid xor key from {requestIP}")
        return HTTPResponse(status=400, body="Invalid xor key")
    #check if interface exists
    if not os.path.isfile(f"{folder}/links/{payload['interface']}.sh"):
        logging.info(f"Invalid link from {requestIP}")
        doWeContinue(requestIP,"update",10)
        return HTTPResponse(status=400, body="invalid link")
    #read private key
    with open(f"{folder}/links/{payload['interface']}.key", 'r') as file: privateKeyServer = file.read()
    #get public key from private key
    publicKeyServer = wg.getPublic(privateKeyServer)
    #check if they match
    if payload['publicKeyServer'] != publicKeyServer:
        logging.info(f"Invalid public key from {requestIP}")
        doWeContinue(requestIP,"update",10)
        return HTTPResponse(status=400, body="invalid public key")
    #always apply the mutex
    with updateMutex:
        #update
        wg.setInterface(payload['interface'],"down")
        logging.info(f"{payload['interface']} updating link")
        wg.updateLink(payload['interface'],payload)
        wg.setInterface(payload['interface'],"up")
        #the pipe is fetched every 100ms, make sure we wait until the data is fetched
        if "cost" in payload: time.sleep(0.1)
    return HTTPResponse(status=200, body="link updated")

@route(f'{config["secret"]}/disconnect', method='POST')
def index():
    if request.content_length > 1000: abort(413)
    requestIP = getReqIP()
    shallWeContinue = doWeContinue(requestIP,"disconnect")
    if not shallWeContinue:
        logging.info(f"{requestIP} blocked due to rate limit.")
        abort(429)
    payload = json.load(request.body)
    #validate interface name
    if "interface" in payload and not validate.interface(payload['interface']):
        logging.info(f"Missing or invalid interface from {requestIP}")
        return HTTPResponse(status=400, body="Invalid Interface")
    #block any other requests to prevent issues regarding port and ip assignment
    with connectMutex:
        #check if interface exists
        if not os.path.isfile(f"{folder}/links/{payload['interface']}.sh"):
            logging.info(f"Invalid link from {requestIP}")
            doWeContinue(requestIP,"disconnect",10)
            return HTTPResponse(status=400, body="invalid link")
        #read private key
        with open(f"{folder}/links/{payload['interface']}.key", 'r') as file: privateKeyServer = file.read()
        #get public key from private key
        publicKeyServer = wg.getPublic(privateKeyServer)
        #check if they match
        if payload['publicKeyServer'] != publicKeyServer:
            logging.info(f"Invalid public key from {requestIP}")
            doWeContinue(requestIP,"disconnect",10)
            return HTTPResponse(status=400, body="invalid public key")
        #terminate the link
        if "wait" in payload and payload['wait'] == False:
            terminateLink(folder,payload['interface'],False)
            logging.info(f"{payload['interface']} terminated")
        else:
            termination = Thread(target=terminateLink, args=([folder,payload['interface']]))
            termination.start()
            logging.info(f"{payload['interface']} started termination thread")
    return HTTPResponse(status=200, body="link terminated")
listen = f"{subnetPrefix}.{config['id']}.1"
run(host=listen, port=config['listenPort'], server='paste')