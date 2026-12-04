<?xml version="1.0" encoding="utf-8"?>
<!DOCTYPE TS>
<TS version="2.1" language="pl" sourcelanguage="en">
<context>
    <name>FieldPanel</name>
    <message>
        <source>Distance field</source>
        <translation>Pole odległości</translation>
    </message>
    <message>
        <source>Slice &amp;axis:</source>
        <translation>&amp;Oś przekroju:</translation>
    </message>
    <message>
        <source>Move the slice through the voxel grid</source>
        <translation>Przesuń przekrój przez siatkę wokselową</translation>
    </message>
    <message>
        <source>Layer {index} of {count}, {axis} = {position} mm</source>
        <translation>Warstwa {index} z {count}, {axis} = {position} mm</translation>
    </message>
    <message>
        <source>No distance field yet. Use Analyze to compute it.</source>
        <translation>Brak pola odległości. Użyj polecenia Analizuj, aby je obliczyć.</translation>
    </message>
    <message>
        <source>Voxel spacing: {x} × {y} × {z} mm</source>
        <translation>Rozmiar woksela: {x} × {y} × {z} mm</translation>
    </message>
    <message>
        <source>Voxel grid: {nx} × {ny} × {nz} cells</source>
        <translation>Siatka wokselowa: {nx} × {ny} × {nz} komórek</translation>
    </message>
    <message>
        <source>Voxels inside the solid: {count}</source>
        <translation>Woksele wewnątrz bryły: {count}</translation>
    </message>
    <message>
        <source>Thinnest wall (estimate): {thickness} mm</source>
        <translation>Najcieńsza ścianka (szacunek): {thickness} mm</translation>
    </message>
    <message>
        <source>Voxels across the thinnest wall: {count} (at least {minimum})</source>
        <translation>Wokseli na grubości najcieńszej ścianki: {count} (co najmniej {minimum})</translation>
    </message>
    <message>
        <source>Maximum distance: {distance} mm</source>
        <translation>Największa odległość: {distance} mm</translation>
    </message>
    <message>
        <source>Computed in {seconds} s</source>
        <translation>Obliczono w {seconds} s</translation>
    </message>
    <message>
        <source>No warnings.</source>
        <translation>Brak ostrzeżeń.</translation>
    </message>
    <message>
        <source>Warnings:</source>
        <translation>Ostrzeżenia:</translation>
    </message>
    <message>
        <source>Only {count} voxels across the thinnest wall (at least {minimum} are needed); the distance field may be inaccurate.</source>
        <translation>Tylko {count} wokseli na grubości najcieńszej ścianki (potrzeba co najmniej {minimum}); pole odległości może być niedokładne.</translation>
    </message>
    <message>
        <source>The cell limit forces a coarser voxel spacing of {spacing} mm.</source>
        <translation>Limit liczby komórek wymusza większy rozmiar woksela: {spacing} mm.</translation>
    </message>
    <message>
        <source>No voxel center lies inside the solid; the spacing is too coarse.</source>
        <translation>Żaden środek woksela nie leży wewnątrz bryły; siatka jest zbyt rzadka.</translation>
    </message>
</context>
<context>
    <name>MainWindow</name>
    <message>
        <source>&amp;File</source>
        <translation>&amp;Plik</translation>
    </message>
    <message>
        <source>&amp;Open STL...</source>
        <translation>&amp;Otwórz STL...</translation>
    </message>
    <message>
        <source>Open a casting model in STL format</source>
        <translation>Otwórz model odlewu w formacie STL</translation>
    </message>
    <message>
        <source>&amp;Quit</source>
        <translation>&amp;Zakończ</translation>
    </message>
    <message>
        <source>A&amp;nalysis</source>
        <translation>A&amp;naliza</translation>
    </message>
    <message>
        <source>&amp;Analyze</source>
        <translation>&amp;Analizuj</translation>
    </message>
    <message>
        <source>Generate a voxel grid of the casting model and compute its distance field</source>
        <translation>Wygeneruj siatkę wokselową modelu odlewu i oblicz jego pole odległości</translation>
    </message>
    <message>
        <source>Tool bar</source>
        <translation>Pasek narzędzi</translation>
    </message>
    <message>
        <source>&amp;Language</source>
        <translation>&amp;Język</translation>
    </message>
    <message>
        <source>&amp;Help</source>
        <translation>Pomo&amp;c</translation>
    </message>
    <message>
        <source>&amp;About</source>
        <translation>&amp;O programie</translation>
    </message>
    <message>
        <source>Analyzing: generating the voxel grid...</source>
        <translation>Analiza: generowanie siatki wokselowej...</translation>
    </message>
    <message>
        <source>Analyzing: computing the distance field...</source>
        <translation>Analiza: obliczanie pola odległości...</translation>
    </message>
    <message>
        <source>Distance field ready. Voxel spacing {spacing} mm, warnings: {count}. The 3D view is not available, so no slice is shown.</source>
        <translation>Pole odległości gotowe. Rozmiar woksela {spacing} mm, ostrzeżenia: {count}. Widok 3D jest niedostępny, więc przekrój nie jest wyświetlany.</translation>
    </message>
    <message>
        <source>Distance field ready. Voxel spacing {spacing} mm, warnings: {count}.</source>
        <translation>Pole odległości gotowe. Rozmiar woksela {spacing} mm, ostrzeżenia: {count}.</translation>
    </message>
    <message>
        <source>Ready. Showing a demo solid.</source>
        <translation>Gotowe. Wyświetlana jest przykładowa bryła.</translation>
    </message>
    <message>
        <source>Casting model: {name}</source>
        <translation>Model odlewu: {name}</translation>
    </message>
    <message>
        <source>Distance to the surface [mm]</source>
        <translation>Odległość od powierzchni [mm]</translation>
    </message>
    <message>
        <source>The 3D view is not available: this computer does not support OpenGL {version}. Install or update the graphics card driver.</source>
        <translation>Widok 3D jest niedostępny: ten komputer nie obsługuje OpenGL {version}. Zainstaluj lub zaktualizuj sterownik karty graficznej.</translation>
    </message>
    <message>
        <source>About {app}</source>
        <translation>O programie {app}</translation>
    </message>
    <message>
        <source>{app}, version {version}.

Design of risers and gating systems for castings, with a source for every number.</source>
        <translation>{app}, wersja {version}.

Projektowanie nadlewów i układów wlewowych odlewów, ze źródłem każdej liczby.</translation>
    </message>
    <message>
        <source>Open STL</source>
        <translation>Otwórz STL</translation>
    </message>
    <message>
        <source>STL files (*.stl *.STL)</source>
        <translation>Pliki STL (*.stl *.STL)</translation>
    </message>
    <message>
        <source>millimeters (mm)</source>
        <translation>milimetry (mm)</translation>
    </message>
    <message>
        <source>centimeters (cm)</source>
        <translation>centymetry (cm)</translation>
    </message>
    <message>
        <source>meters (m)</source>
        <translation>metry (m)</translation>
    </message>
    <message>
        <source>STL unit</source>
        <translation>Jednostka STL</translation>
    </message>
    <message>
        <source>Length unit of the coordinates in {name}:</source>
        <translation>Jednostka długości współrzędnych w pliku {name}:</translation>
    </message>
    <message>
        <source>Cannot open STL</source>
        <translation>Nie można otworzyć pliku STL</translation>
    </message>
    <message>
        <source>The file {name} could not be read as an STL model.</source>
        <translation>Nie można odczytać pliku {name} jako modelu STL.</translation>
    </message>
    <message>
        <source>Analysis failed</source>
        <translation>Analiza nie powiodła się</translation>
    </message>
    <message>
        <source>The distance field could not be computed:
{reason}</source>
        <translation>Nie udało się obliczyć pola odległości:
{reason}</translation>
    </message>
</context>
</TS>
