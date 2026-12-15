import sys,re
def parse(path):
    L=open(path,encoding='latin1').read().split('\n')
    fields=[];vals=[];i=0
    # find innermost array block with :field names then values
    for ln in L:
        if ln.startswith(':') and '=' not in ln: fields.append(ln[1:])
        elif ln.startswith('[') or ln.startswith('='):
            v=ln.split('=',1)[1]; vals.append(v)
    n=len(fields)
    rows=[vals[k:k+n] for k in range(0,len(vals),n)]
    return fields,rows
f,r=parse(sys.argv[1])
print(f,len(r))
for i,x in enumerate(r[:int(sys.argv[2]) if len(sys.argv)>2 else 400]): print(i+1,x)
