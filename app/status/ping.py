import xml.etree.ElementTree as ET
import os
import re
import subprocess
import time
from ipaddress import IPv4Address, IPv4Network
from urllib.parse import urlsplit, urlunsplit

import ipinfo
import requests

from app.ev import EV

geo_cache:dict = {}

def get_request(url: str):
    if not re.search('[a-zA-Z]', url): # if string does not contain letters (not a domain name)
        return
    url = "http://" + url
    header: dict = {'User-Agent': 'Booth Finder ping (nashvilletalkinglibrary@gmail.com)'}
    response = requests.get(url=url, headers=header, timeout=8)
    if response.status_code < 500:
        return True

def ping(host) -> bool:
    param = '-n' if 'nt' in os.name.lower() else '-c'
    command = ['ping', param, '1', host]
    
    # keep the output quiet (varies depending on the OS) 
    if 'nt' in os.name.lower():
        command.extend(['>', 'nul', '2>&1'])
    else:
        command.extend(['>', '/dev/null', '2>&1'])

    # Join the command list into a single string for subprocess.call
    command_str = ' '.join(command)

    time.sleep(0.5)

    if subprocess.call(command_str, shell=True) == 0:
        return True
    # some servers don't allow pings. if we have a domain name, try to make a regular GET request instead
    if get_request(url=host):
        return True

def is_local_IP(ip: str) -> bool:
    """Return whether the address is valid IPv4 in the 10.0.0.0/8 range."""
    try:
        return IPv4Address(ip) in IPv4Network("10.0.0.0/8")
    except ValueError:
        return False


def geolocation(ip: str) -> str:
    '''
    the service we use to retreive this data rate limits us. since IP addresses
    tend not to change too much, we can safely cache the values. We're
    only caching to a global variable, so every time you restart the program (redeploy),
    the cache is emptied.
    '''
    if is_local_IP(ip):
        return "Metro/Local"

    try:
        token = EV().IPInfoToken
        if ip in geo_cache:
            return geo_cache.get(ip)
        handler = ipinfo.getHandler(token)
        details = handler.getDetails(ip)
        location = f"{details.city} ({details.region})"
        geo_cache.update({ip: location})
        return location
    except:
        # if we've exceeded our request limit for the month
        return "geolocation?"

class Icecast:
    def __init__(self) -> None:
        self.icecast_URL = "https://stream.talkinglibrary.nashville.gov/admin/stats.xml"
        self.ev = EV()
        self.icecast_tree = self.get_tree()
        self.mount_list = self.get_mount_list()
        self.mounts = self.check_mounts()
        self.listeners = self.get_listeners()
        self.server_start = self.get_server_start()
        self.outgoing_kbitrate = self.get_outgoing_kbitrate()
        self.sources = self.get_sources()

    def get_tree(self) -> ET.ElementTree:
        header = {'User-Agent': 'Booth Finder'}
        tree = requests.get(self.icecast_URL, auth=(self.ev.icecast_user, self.ev.icecast_pass), headers=header)
        tree = tree.text
        tree = ET.fromstring(tree)
        return tree
    
    def get_mount_list(self) -> list:
        mount_list = []
        tree = self.icecast_tree
        try:
            mountpoints = tree.findall("source")
            for mount in mountpoints:
                mount = mount.get("mount")
                mount_list.append(mount)
        except:
            mount_list.append("cannot get mounts")
        return mount_list

    def check_mounts(self) -> list:
        mount_list = []
        tree = self.icecast_tree
        mountpoints = tree.findall('source')
        for mount in mountpoints:
            listenurl = mount.findtext("listenurl") or "-"
            parts = urlsplit(listenurl)
            if parts.port == 8000:
                parts = parts._replace(netloc=parts.netloc.rsplit(":", 1)[0])
                listenurl = urlunsplit(parts)

            # Not all mounts have all the same data. This is a little messy but it's (perhaps) the easiest way to do it   
            mount_list.append( 
                    {"name": mount.get('mount'),
                    "stream_start":  mount.find("stream_start").text if mount.find("stream_start") != None else "-",
                    "listeners": mount.find("listeners").text if mount.find("listeners") != None else "-",
                    "audio_info": mount.find("audio_info").text if mount.find("audio_info") != None else "-",
                    "title": mount.find("title").text if mount.find("title") != None else "-",
                    "listenurl": listenurl
                    }
                )

        return mount_list

    def get_listeners(self) -> str:
        tree = self.icecast_tree
        try:
            listeners = tree.find('listeners').text
            return listeners
        except:
            return "-"

    def get_server_start(self) -> str:
        tree = self.icecast_tree
        try:
            server_start = tree.find('server_start').text
            return server_start
        except: 
            return "-"

    def get_outgoing_kbitrate(self) -> str:
        tree = self.icecast_tree
        try:
            bitrate = tree.find('outgoing_kbitrate').text
            return bitrate
        except: return "-"
    
    def get_sources(self) -> str:
        tree = self.icecast_tree
        try:
            sources = tree.find("sources").text
            return sources
        except:
            return "-"

    def user_agent_ip(self, mount) -> list:
        icecast_URL = f"https://stream.talkinglibrary.nashville.gov/admin/listclients?mount=/{mount}"
        header = {'User-Agent': 'Booth Finder'}
        tree = requests.get(icecast_URL, auth=(self.ev.icecast_user, self.ev.icecast_pass), headers=header)
        tree = tree.text
        tree = ET.fromstring(tree)
        mountpoint = tree.find('source')
        agents = []
        try:
            listeners = mountpoint.findall('listener')
            for listener in listeners:
                IP_address = listener.find("ip").text
                geo = geolocation(ip=IP_address)

                user_agent = listener.find('useragent').text

                connected = listener.find("connected").text
                connected = str(round(int(connected) / 60, 1)) # convert to minutes, round to one decimal

                agents.append({
                    "ip": IP_address,
                    "location": geo,
                    "user_agent": user_agent,
                    "connected_minutes": connected,
                })
            return agents
        except:
            return agents
        
    def metadata_to_icecast(self, mountpoint, title):
        user: str = self.ev.icecast_user
        password: str = self.ev.icecast_pass
        url = f'https://stream.talkinglibrary.nashville.gov/admin/metadata?mount=/{mountpoint}&mode=updinfo&song={title}'
        send = requests.get(url, auth = (user, password))
        if send.status_code == 200:
            return {"response": f"Now Playing title for /{mountpoint} has been updated to {title}"}, 200
        return {"response": "Unable to update Now Playing title...problem on server..."}, 500
