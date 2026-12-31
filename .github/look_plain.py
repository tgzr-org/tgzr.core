# TEMPORARY: the same page in a bare WebKitGTK window, without our program
import os, sys, importlib.util, threading, http.server, gi
gi.require_version("Gtk","3.0"); gi.require_version("WebKit2","4.1")
from gi.repository import Gtk, WebKit2, GLib
s=importlib.util.spec_from_file_location("i","packages/tgzr.edge.desktop_rust/tests/real_input.py"); I=importlib.util.module_from_spec(s); s.loader.exec_module(I)
PAGE="<!doctype html><body style='margin:0;height:100vh;background:#246'><script>document.onclick=()=>{document.onfullscreenchange=()=>setTimeout(()=>document.title=document.fullscreenElement?'full':'back',700);document.documentElement.requestFullscreen()};document.title='ready'</script>"
w=Gtk.Window(); w.set_default_size(900,600); v=WebKit2.WebView(); w.add(v); w.show_all()
v.connect("notify::title",lambda *a:(print("plain:",v.get_title(),flush=True), v.get_title()=="ready" and GLib.timeout_add(700,lambda:(not os.environ.get('NOCLICK') and (I.click_centre(),print('clicked',flush=True))) and False), v.get_title()=="full" and Gtk.main_quit()))
v.load_html(PAGE,"http://127.0.0.1/"); GLib.timeout_add_seconds(10,Gtk.main_quit); Gtk.main()
