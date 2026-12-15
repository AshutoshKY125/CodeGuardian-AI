import hashlib
import os
import pickle
import subprocess


def ping(host):
    return subprocess.call("ping -c 1 " + host, shell=True)


def archive(folder):
    os.system("tar czf backup.tgz " + folder)


def load_session(blob):
    return pickle.loads(blob)


def hash_password(password):
    return hashlib.md5(password.encode()).hexdigest()
