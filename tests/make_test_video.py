"""A 60 s test video with known answers: slides that build up, blank flashes at every cut, a text shown for 0.6 s, small text,
two voices, a beep, music at 120 BPM in C major, a silence. Windows only: it uses the built-in David and Zira voices and Arial.
Needs numpy, pillow and ffmpeg. Writes test.mp4 (and its parts) into the current folder."""
import subprocess, os, numpy as np, wave
from PIL import Image, ImageDraw, ImageFont
F=lambda s:ImageFont.truetype('C:/Windows/Fonts/arial.ttf',s)
SL=[(0,12,(20,24,60),['Quarterly results','Revenue 48.2 million','Profit 9.1 million','Growth 17 percent']),(12,24,(60,20,24),['Risk checklist','Max loss 250 dollars','Two trades per day','Stop after red day']),
    (24,36,(15,50,30),['System diagram']),(36,48,(50,45,15),['Contact page','support@example.org','Room 4417']),(48,60,(25,25,25),['Thank you'])]
W,H,R=1280,720,10; p=subprocess.Popen(['ffmpeg','-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s',f'{W}x{H}','-r',str(R),'-i','-','-c:v','libx264','-pix_fmt','yuv420p','v.mp4'],stdin=subprocess.PIPE)
for f in range(60*R):
    t=f/R; a,b,bg,L=next(s for s in SL if s[0]<=t<s[1]); im=Image.new('RGB',(W,H),bg); d=ImageDraw.Draw(im); u=t-a
    if u>0.6:                                            # every slide starts blank, then builds line by line until 3 s before its end
        for i,x in enumerate(L):
            if u>0.6+i*2.2: d.text((110,110+i*120),x,font=F(64 if i==0 else 46),fill=(240,240,240))
        if a==24:
            for i,(x,y,s) in enumerate([(150,300,'INPUT A7'),(520,300,'FILTER'),(890,300,'OUTPUT B3')]):
                if u>1.5: d.rectangle((x,y,x+240,y+120),outline=(200,220,200),width=3); d.text((x+30,y+45),s,font=F(28),fill=(240,240,240))
            d.text((900,650),'serial no. ZX-90817',font=F(20),fill=(190,200,190))
            if 5<u<5.6: d.text((420,520),'FLASH CODE 5521',font=F(54),fill=(255,220,60))
    p.stdin.write(im.tobytes())
p.stdin.close(); p.wait()
def say(txt,voice,out):
    subprocess.run(['powershell','-NoProfile','-Command',f"Add-Type -AssemblyName System.Speech;$s=New-Object System.Speech.Synthesis.SpeechSynthesizer;$s.SelectVoice('{voice}');$s.SetOutputToWaveFile('{os.path.abspath(out)}');$s.Speak('{txt}');$s.Dispose()"],check=True)
    r=subprocess.run(['ffmpeg','-v','error','-i',out,'-ac','1','-ar','44100','-f','f32le','-'],capture_output=True).stdout; return np.frombuffer(r,np.float32)
D,Z='Microsoft David Desktop','Microsoft Zira Desktop'
lines=[(0.5,D,'Welcome everyone. This quarter our revenue reached forty eight million dollars.'),(6.8,Z,'Thank you. What about the profit margin this year?'),(12.6,D,'First, the rules. Never risk more than two hundred and fifty dollars.'),(18.6,Z,'And how many trades can I take each day?'),(24.5,D,'Now look at the diagram. The filter sits in the middle of the system.'),(36.5,Z,'If you need help, send us an email and visit the room downstairs.')]
sr=44100; x=np.zeros(60*sr,np.float32)
for i,(t,v,s) in enumerate(lines): y=say(s,v,f'l{i}.wav'); a=int(t*sr); x[a:a+len(y)]+=y[:len(x)-a]*0.8; print(t,round(t+len(y)/sr,1),v.split()[1])
n=np.arange(int(1.0*sr))/sr; a=int(31.5*sr); x[a:a+len(n)]+=0.5*np.sin(2*np.pi*1000*n)
rng=np.random.default_rng(1)                               # 48-60 s: music, 120 BPM, C - F - G - C
for b in range(24):
    a=int((48+b*0.5)*sr); m=np.arange(int(0.45*sr))/sr; ch=[(261.6,329.6,392),(349.2,440,523.3),(392,493.9,587.3),(261.6,329.6,392)][(b//4)%4]
    y=sum(np.sin(2*np.pi*f*k*m)/k**1.5 for f in ch for k in(1,2,3))*np.exp(-m*5)*0.12; k=np.sin(2*np.pi*(50+80*np.exp(-m*40))*m)*np.exp(-m*14)*0.5; hh=rng.normal(size=len(m))*np.exp(-m*90)*0.12; x[a:a+len(m)]+=(y+k+hh)[:len(x)-a]
x[int(43*sr):int(47*sr)]=0
w=wave.open('a.wav','wb'); w.setnchannels(1); w.setsampwidth(2); w.setframerate(sr); w.writeframes((np.clip(x,-1,1)*32767).astype(np.int16).tobytes()); w.close()
subprocess.run(['ffmpeg','-v','error','-y','-i','v.mp4','-i','a.wav','-c:v','copy','-c:a','aac','test.mp4'],check=True)
