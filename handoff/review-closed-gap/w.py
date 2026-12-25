import c
from mrfoundry.mesh import generate_voxel_grid
from mrfoundry.mesh.shell_gaps import closed_gap_area_m2
def main():
    # which spacing makes the second value wrong by facet depth: r35 n16
    m=c.join([c.T._plate_with_hole(.035,16),c.T._neck(.035,16,.5)],True)
    for h in (.00125,.001,.0008,.0007,.0006,.0005,.0004):
        x=c.analyze_casting_model(m,h); w=c.T._warning(x); e=c.T._exact_modulus_m(.035,16)
        print(h, f"{(x.modulus.modulus_m/e-1)*100:.1f}", w and f"{(w.value/e-1)*100:.1f}",flush=True)
if __name__=="__main__": main()
