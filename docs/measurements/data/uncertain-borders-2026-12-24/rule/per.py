import json,numpy as np
for tag in("cal","held"):
    J=json.load(open(f"raw/scores_{tag}.json")); print("==",tag)
    for n in J:
        s=J[n]["sc"]; w=(np.array(s["W"])>6)|(np.array(s["below.5"])>.1)
        for z,S in enumerate(J[n]["S"]):
            k="UNST" if S>=.1 else "stab" if S<=.05 else "neith"
            if (k=="UNST" and not w[z].all()) or (k=="stab" and w[z].any()): print(n,z,k,"S %.1f N %.1f"%(100*S,100*J[n]["N"][z]),"warned",w[z].sum(),"of",w[z].size)
