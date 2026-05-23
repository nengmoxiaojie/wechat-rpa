import winreg, sys

def read_key(hive, path, depth=0):
    prefix = '  ' * depth
    try:
        with winreg.OpenKey(hive, path) as key:
            sys.stdout.buffer.write(f'{prefix}[{path}]\n'.encode('utf-8'))
            i = 0
            while True:
                try:
                    name, val, t = winreg.EnumValue(key, i)
                    sys.stdout.buffer.write(f'{prefix}  {name} = {repr(val)}\n'.encode('utf-8'))
                    i += 1
                except OSError:
                    break
            # 递归子键（只深入一层）
            if depth < 1:
                i = 0
                while True:
                    try:
                        subkey = winreg.EnumKey(key, i)
                        read_key(hive, path + '\\' + subkey, depth+1)
                        i += 1
                    except OSError:
                        break
    except FileNotFoundError:
        sys.stdout.buffer.write(f'{prefix}[不存在] {path}\n'.encode('utf-8'))

read_key(winreg.HKEY_CURRENT_USER, r'Software\Tencent\WeChat')
