import sys,subprocess,bisect,re
S='/tmp/claude-1000/s/901010076893/scratchpad'
syms={};addrs=set()
for l in open(S+'/enc.nm'):
    p=l.split()
    if len(p)==3 and p[1] in 'Tt':
        a=int(p[0],16); syms.setdefault(p[2],a); addrs.add(a)
addrs=sorted(addrs)
for name in sys.argv[1:]:
    a=syms.get(name)
    if a is None:
        c=[k for k in syms if name in k]; print('nosym',name,c[:10]); continue
    i=bisect.bisect_right(addrs,a); e=addrs[i] if i<len(addrs) else a+2000
    out=subprocess.run(['objdump','-d','--no-show-raw-insn','-M','intel',f'--start-address={a:#x}',f'--stop-address={e:#x}',S+'/ctl/encore'],capture_output=True,text=True).stdout
    print('\n'.join(out.splitlines()[6:]))
