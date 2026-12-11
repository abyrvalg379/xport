import bpy
import os
import sys
import re
import json
import subprocess
import threading
import http.server
from typing import Any, Dict



class RequestHandler(http.server.BaseHTTPRequestHandler):
    
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-type', 'text/html')
        self.end_headers()
        self.wfile.write(b"Blender server running")
    
    def do_POST(self):
        
        # Read the request body
        content_length = int(self.headers['Content-Length'])
        post_data = self.rfile.read(content_length)
        data = json.loads(post_data.decode('utf-8'))
        
        
        # Handle the command
        response = self.handle_request(data)
        
        # Send the response
        self.send_response(200)
        self.send_header('Content-type', 'application/json')
        self.end_headers()
        
        self.wfile.write(json.dumps(response).encode('utf-8'))
    
    def handle_request(self, data: Dict[str, Any]) -> Dict[str, Any]:
        """Handle incoming commands"""

        # Команды выполняем на главном потоке напрямую через модуль импорта.
        # bpy.ops.h2b.import_json здесь не годится: после reload аддона
        # оператор может быть уже удалён (StructRNA removed) — сервер отвечает
        # 200, а импорт молча не выполняется (поймано 11.12: «экспорт не идёт»).
        # Модуль берём из sys.modules в момент вызова, чтобы reload подхватывался
        # без перезапуска сервера.
        def _run_commands():
            import importlib
            import traceback

            try:
                mod = sys.modules.get('houdini_bridge.h2b_import')
                if mod is None:
                    mod = importlib.import_module('houdini_bridge.h2b_import')
                # В таймере bpy.context урезан (нет view_layer/window) —
                # execute_commands падает на active_layer_collection.
                # Подкладываем контекст первого окна.
                win = None
                try:
                    wm = bpy.context.window_manager
                    win = wm.windows[0] if wm and wm.windows else None
                except Exception:
                    win = None
                if win is not None:
                    with bpy.context.temp_override(window=win,
                                                   screen=win.screen,
                                                   view_layer=win.view_layer):
                        mod.execute_commands(data, from_server=True)
                else:
                    mod.execute_commands(data, from_server=True)
            except Exception:
                print("XPORT import failed:\n" + traceback.format_exc())
            return None

        bpy.app.timers.register(_run_commands, first_interval=0.0)

        return {"status": "success", "message": f"Executing commands"}



class BridgeServer:
    host = 'localhost'
    port = 5335
    _server = None
    _thread = None

    @classmethod
    def start_server(cls):
        if cls._server:
            return

        try:
            cls._server = http.server.HTTPServer(
                (cls.host, cls.port), RequestHandler)
        except OSError as e:
            # port already held by another (or this) Blender instance —
            # that instance serves H->B imports; addon must keep working
            print('BRIDGE: HTTP server not started on %s:%s (%s)'
                  % (cls.host, cls.port, e))
            cls._server = None
            return
        cls._thread = threading.Thread(target=cls._server.serve_forever,
                                       daemon=True)
        cls._thread.start()

    @classmethod
    def stop_server(cls):
        if not cls._server:
            return
            
        cls._server.shutdown()
        cls._server.server_close()
        cls._server = None 
        cls._thread = None

    @classmethod
    def is_running(cls):
        return cls._server is not None



class ServerReset(bpy.types.Operator):
    bl_idname = "bridge.reset_server"
    bl_label = "Reset Houdini to Blender Server"

    def execute(self, context):
        BridgeServer.stop_server()
        BridgeServer.start_server()
        return {'FINISHED'}





def get_python_paths(exe_path, houdini_version):
    """Get Python libs path for Mac"""

    
    
    if sys.platform == "darwin":
        
        # Start
        # /Applications/Houdini/Houdini20.5.278/Houdini Indie 20.5.278.app/Contents/MacOS/hindie
        # Goal
        # /Applications/Houdini/Houdini20.5.278/Frameworks/Python.framework/Versions/3.11/lib/python3.11/site-packages
        # /Applications/Houdini/Houdini20.5.278/Frameworks/Houdini.framework/Versions/20.5/Resources/houdini/python3.11libs
        
        
        base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(exe_path))))
        
        # Python site-packages
        # For rpyc
        current_python = os.path.join(base_dir, 'Frameworks', 'Python.framework', 'Versions', 'Current')
        real_python_path = os.path.realpath(current_python)
        python_version = os.path.basename(real_python_path)  # e.g. "3.11"
        site_packages = os.path.join(real_python_path, 'lib', f'python{python_version}', 'site-packages')
        
        #site_packages_forces = os.path.join(real_python_path, 'lib', f'python{python_version}', 'site-packages-forced')

        if not os.path.exists(site_packages):
            return None
        
        # PythonX.XXlibs
        # For hrpyc
        libs_path = os.path.join(base_dir, 'Frameworks', 'Houdini.framework', 'Versions', f'{houdini_version}', 'Resources', 'houdini', f'python{python_version}libs')
        
        if not os.path.exists(libs_path):
            return None
        
        
        return [site_packages,libs_path]
    
    
    elif sys.platform == "win32":
        # Frome this path C:\Program Files\Side Effects Software\Houdini 20.5.445\bin\houdini.exe
        # Find these two paths
        # C:\Program Files\Side Effects Software\Houdini 20.5.410\python311\lib\site-packages\
        # C:\Program Files\Side Effects Software\Houdini 20.5.410\houdini\python3.11libs

        # Portable version: D:\3D\programas\Houdini INDIE 20.5.593\Houdini INDIE 20.5.593\SideFX Houdini INDIE 20.5.593 Win x64\Houdini_Indie\bin\hindie.steam.exe
        # Should work the same
        
        # Get Houdini root directory (up two levels from exe)
        base_dir = os.path.dirname(os.path.dirname(exe_path))

        print("Base dir:", base_dir)
		
        
        python_dirs = [d for d in os.listdir(base_dir) if d.startswith('python')]
        if not python_dirs:
            return None

        print(python_dirs)
        
        # Find highest version (e.g. python311 -> 311)
        highest_version = 0
        highest_dir = ''
        for d in python_dirs:
            version = int(d.replace('python',''))
            if version > highest_version:
                highest_version = version
                highest_dir = d

        python_dir = highest_dir
        # Convert 311 -> 3.11
        python_version = f"{str(highest_version)[0]}.{str(highest_version)[1:]}"
        
        # Construct paths
        site_packages = os.path.join(base_dir, python_dir, 'lib', 'site-packages')
        libs_path = os.path.join(base_dir, 'houdini', f'python{python_version}libs')
        print("site_packages:",site_packages)
        print("libs_path:",libs_path)
        
        # Verify paths exist
        if not os.path.exists(site_packages) or not os.path.exists(libs_path):
            return None
        
        return [site_packages, libs_path]
    
    else:
        # From this path /opt/hfs21.0.512/bin/houdini-bin
        # Find these paths:
        # /opt/hfs21.0.512/python/lib/python3.11/site-packages/
        # /opt/hfs21.0.512/houdini/python3.11libs/
        
        # Get Houdini root directory (up one level from bin)
        base_dir = os.path.dirname(os.path.dirname(exe_path))
        
        # Find python version from lib directory
        lib_dir = os.path.join(base_dir, 'python', 'lib')
        python_versions = [d for d in os.listdir(lib_dir) if d.startswith('python')]
        
        if not python_versions:
            return None
        
        # Find highest version numerically (e.g. python3.11 -> 311)
        highest_version = 0
        highest_version_str = ""
        for d in python_versions:
            version_str = d.replace('python', '')  # "3.11"
            version_num = int(version_str.replace('.', ''))  # 311
            if version_num > highest_version:
                highest_version = version_num
                highest_version_str = version_str
        
        python_version = highest_version_str
        
        # Construct paths
        site_packages = os.path.join(lib_dir, f'python{python_version}', 'site-packages')
        libs_path = os.path.join(base_dir, 'houdini', f'python{python_version}libs')
        
        # Verify paths exist
        if not os.path.exists(site_packages) or not os.path.exists(libs_path):
            return None
        
        return [site_packages, libs_path]
    
    return None


def get_houdini_exe():
    """Find Houdini's executable path across platforms"""
    
    if sys.platform == "win32":
        houdini_names = ['houdini.exe', 'houdinifx.exe', 'hindie.exe', 'houdinicore.exe', 'happrentice.exe','hindie.steam.exe']
    elif sys.platform == 'darwin':
        houdini_names = ['houdini', 'houdinifx', 'hindie', 'houdinicore', 'happrentice']
    else:
        houdini_names = ['houdini', 'houdini-bin', 'houdinifx', 'houdinifx-bin', 'hindie', 'hindie-bin', 'houdinicore', 'houdinicore-bin', 'happrentice', 'happrentice-bin']
    
	
    if sys.platform == "win32":
        path = os.path.join(os.path.dirname(__file__), "lib", "windows")
    elif sys.platform == "darwin":
        path = os.path.join(os.path.dirname(__file__), "lib", "mac")
    else: # Linux
        path = os.path.join(os.path.dirname(__file__), "lib", "linux")

    print(f"BRIDGE - added path:{path}")
    
    if path not in sys.path:
        sys.path.append(path)
		
	
    import psutil
    procs = psutil.process_iter(['name', 'exe'])

    for proc in procs:
        try:
            name = proc.info['name'].lower()
            if name in houdini_names:
                print(f"Name: {name} exe: {proc.exe()}")
                return proc.exe(), name
                
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess) as e:
            print(f"BRIDGE - psutil failed:\n {e}")
            continue
    return None, None


def get_houdini_version(exe_path):

    # Example
    # Mac: /Applications/Houdini/Houdini20.5.278/Houdini Indie 20.5.278.app/Contents/MacOS/hindie
    # Windows: C:\Program Files\Side Effects Software\Houdini 20.5.278\bin\houdini.exe
    # Linux: /opt/hfs21.0.512/bin/houdini-bin
    # Windows portable: D:\3D\programas\Houdini INDIE 20.5.593\Houdini INDIE 20.5.593\SideFX Houdini INDIE 20.5.593 Win x64\Houdini_Indie\bin \hindie.steam.exe
    
    # Try Houdini pattern first (Mac/Windows)
    version_match = re.search(r'Houdini[\s\w]*?(\d+\.\d+\.\d+)', exe_path, re.IGNORECASE)
    if version_match:
        full_version = version_match.group(1)  # 20.5.278
        base_version = '.'.join(full_version.split('.')[:2])  # 20.5
        return full_version, base_version
    
    # Try hfs pattern (Linux)
    version_match = re.search(r'hfs(\d+\.\d+\.\d+)', exe_path)
    if version_match:
        full_version = version_match.group(1)  # 21.0.512
        base_version = '.'.join(full_version.split('.')[:2])  # 21.0
        return full_version, base_version
    
    return None, None
    


def get_houdini_connection():
    """Main function to get Houdini's Connection details"""
    
    
    houdini_full_names = {
        'houdini': 'Houdini FX',
        'houdinifx': 'Houdini FX',
        'hindie': 'Houdini Indie', 
        'houdinicore': 'Houdini Core',
        'happrentice': 'Houdini Apprentice',
    }   
    
    exe_path, exe_name = get_houdini_exe()
    if not exe_path:
        print("No exe path found")
        return None
    
    print(f"Found this houdini instance {exe_path}")
    
    full_version, version = get_houdini_version(exe_path)
    print(f"Found this houdini version: {full_version}")

    if not full_version:
        full_version = ' '
        version = ' '
    
    paths = get_python_paths(exe_path, version)
    print(f"Found this python paths: {paths}")
    
    if not paths:
        return None
    
    connection_dictionary = {
        'exe_path': exe_path,
        'exe_name': exe_name,
        'exe_full_name': houdini_full_names[exe_name.replace('.exe', '').replace('-bin', '').replace('.steam', '')],
        'full_version': full_version,
        'version': version,
        'paths' : paths
    }
    
    print("Connection dictionary:", connection_dictionary)
        
    return connection_dictionary
    

def jump_to_houdini2():
        
    
    exe_full_name = bpy.context.scene.bridge.houdini_exefullname
    
    activate_commands = {
    'darwin': ['osascript', '-e', f'tell application "{exe_full_name}" to activate'],
    'win32': [],
    'linux': []
    }

    if sys.platform == 'darwin':
        subprocess.Popen(activate_commands.get(sys.platform, []))
    else:
        print("Switch to Blender only supported on macOS")
    


def jump_to_houdini():
    exe_full_name = bpy.context.scene.bridge.houdini_exefullname
    # NOTE: For Windows/Linux, 'exe_full_name' should ideally be just "Houdini"
    # or the specific Window Title, not the full path to the executable.

    activate_commands = {
        'darwin': [
            'osascript', '-e',
            f'tell application "{exe_full_name}" to activate'
        ],
        'win32': [
            'powershell', '-NoProfile', '-Command',
            f'(New-Object -ComObject WScript.Shell).AppActivate("{exe_full_name}")'
        ],
        'linux': [
            'wmctrl', '-a', exe_full_name
        ]
    }

    # Execute the platform-specific command
    cmd = activate_commands.get(sys.platform)

    if cmd:
        try:
            # specific flag for windows to prevent a command prompt window from flashing
            startupinfo = None
            if sys.platform == 'win32':
                startupinfo = subprocess.STARTUPINFO()
                startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW

            subprocess.Popen(cmd, startupinfo=startupinfo)
            print(f"Switching to {sys.platform} instance: {exe_full_name}")
        except FileNotFoundError:
            if sys.platform == 'linux':
                print("Error: 'wmctrl' not found. Please install it (sudo apt install wmctrl).")
            else:
                print(f"Error: Could not execute switch command for {exe_full_name}")
    else:
        print(f"Platform {sys.platform} not supported for switching.")



def _bridge_port_busy(port=18811):
    """Cheap check: is the Houdini hrpyc bridge listening?"""
    import socket
    s = socket.socket()
    s.settimeout(0.25)
    try:
        return s.connect_ex(('127.0.0.1', port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def autoconnect_tick():
    """Background timer: connect automatically while Houdini's hrpyc
    bridge is up, and drop the panel's connected state when it goes down.
    The heavy reconnect (psutil scan + hrpyc) only runs when the bridge
    port is actually open, so idle cost is one cheap socket probe."""
    try:
        bl = bpy.context.scene.bridge
    except Exception:
        return 3.0

    busy = _bridge_port_busy()
    if busy and not bl.houdini_connected:
        try:
            bpy.ops.bridge.reconnect()
            print("BRIDGE autoconnect: connected to Houdini")
        except Exception as e:
            print("BRIDGE autoconnect failed:", e)
    elif (not busy) and bl.houdini_connected:
        bl.houdini_connected = False
        print("BRIDGE autoconnect: Houdini bridge is down")
    return 3.0