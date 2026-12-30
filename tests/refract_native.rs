// Include this module from tex/tests.rs in a disposable copy of Refract.
// It uses the host's real project loader, compiler runner and PDF reader.
mod bloodtex_contract {
    use super::*;
    use crate::pdf_raster::{links, text};

    fn job(root: &str, tex: &str) -> Fixture {
        let mut fixture = Fixture::new();
        fixture.toolchain = TexToolchain::for_engine(LatexEngine::BloodTex).unwrap();
        let meta = fixture.dir.join(".refract.json");
        let mut settings: Value = serde_json::from_slice(&fs::read(&meta).unwrap()).unwrap();
        settings["engine"] = "bloodtex".into();
        settings["rootFile"] = root.into();
        fs::write(&meta, settings.to_string()).unwrap();
        let path = fixture.dir.join(root);
        fs::create_dir_all(path.parent().unwrap()).unwrap();
        fs::write(path, tex).unwrap();
        fixture
    }

    fn run(f: &Fixture) -> (BuildResult, Option<io::Result<RetainedPdf>>) {
        compile_with_preview(
            &f.projects, &f.project, &f.toolchain, &AtomicBool::new(false), false,
            |mut command, cancel| {
                // This is a single executable distributed by the host, without a TeX installation.
                for name in ["BLOODTEX_UNICODE_FONT", "BLOODTEX_FONTS_DIR",
                    "BLOODTEX_CM_FONT_DIR", "TEXMF", "TEXMFDIST", "TEXINPUTS",
                    "HOME", "LOCALAPPDATA", "USERPROFILE", "PATH"] {
                    command.env_remove(name);
                }
                run_process(command, cancel)
            },
        ).unwrap()
    }

    fn preview(f: &Fixture, pages: usize) -> RetainedPdf {
        let (result, retained) = run(f);
        assert_eq!(result.exit_code, Some(0), "{}", result.log);
        assert_eq!(result.pdf, Some(f.output.join("main.pdf")));
        #[cfg(windows)]
        render_windows(&fs::read(result.pdf.as_ref().unwrap()).unwrap(), pages).unwrap();
        let doc = retained.expect("missing preview").unwrap();
        let annotations = links::retained_document_links(&doc).unwrap();
        assert_eq!(annotations.len(), pages);
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        {
            use crate::pdf_raster::{PageRequest, portable};
            let sizes = portable::read_retained_page_sizes(&doc).unwrap();
            assert_eq!(sizes.len(), pages);
            let page = portable::render_retained(&doc, PageRequest::project_file(0)).unwrap();
            assert_eq!(page.count as usize, pages);
            assert!(page.rgba.chunks_exact(4).any(|pixel| pixel[0] < 180));
        }
        doc
    }

    fn read(doc: &RetainedPdf, index: u32) -> String {
        let page = text::retained_page_text(doc, index).unwrap();
        page.text(0..page.len())
    }

    #[test]
    fn nested_project_links_and_edits() {
        let source = r"\documentclass{article}
\usepackage{hyperref}
\begin{document}
\section{Overview}\label{intro}
\input{shared/intro}
\newpage
\href{https://example.org/}{External} Section~\ref{intro}.
\end{document}";
        let f = job("reports/café draft.tex", source);
        fs::create_dir_all(f.dir.join("shared")).unwrap();
        fs::write(f.dir.join("shared/intro.tex"), "FirstVersion").unwrap();
        let first = preview(&f, 2);
        assert!(read(&first, 0).contains("FirstVersion"));
        let annotations = links::retained_document_links(&first).unwrap();
        assert!(annotations[1].iter().any(|link| link.target == links::LinkTarget::Page(0)));
        assert!(annotations[1].iter().any(|link|
            matches!(&link.target, links::LinkTarget::External(url) if url == "https://example.org/")));
        fs::write(f.dir.join("shared/intro.tex"), "NextVersion").unwrap();
        let next = preview(&f, 2);
        assert!(read(&next, 0).contains("NextVersion"));
        assert!(read(&first, 0).contains("FirstVersion"));
        assert!(!f.dir.join("reports/café draft.pdf").exists());
    }

    #[test]
    fn editor_source_navigation() {
        // Build with a literal adapter invocation. It has no explicit -synctex flag.
        let root = "reports/café draft.tex";
        let f = job(root, r"\documentclass{article}
\begin{document}
\noindent Start here.\par
\input{shared/intro}
\newpage
\noindent After the break.
\end{document}");
        let part = "shared/intro.tex";
        fs::create_dir_all(f.dir.join("shared")).unwrap();
        fs::write(f.dir.join(part), "% comment\n\\noindent First phrase.\nNext phrase.").unwrap();
        preview(&f, 2);
        let map = f.output.join("main.synctex.gz");
        let editor = env::var_os("BLOODTEX_TEST_EDITOR").is_some();
        assert_eq!(map.is_file(), editor, "wrong default for this distribution");
        if !editor {
            return;
        }
        let cancel = AtomicBool::new(false);
        for (file, line, page) in [(root, 3, 1), (part, 2, 1), (part, 3, 1), (root, 6, 2)] {
            let point = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                         file, line, &cancel).unwrap();
            assert_eq!(point.page, page);
            assert!((110.0..240.0).contains(&point.x));
            assert!((120.0..220.0).contains(&point.y));
            let inside = synctex::PdfPosition { x: point.x + 3., y: point.y - 2., ..point };
            let source = synctex::reverse(&f.projects, &f.project, &f.toolchain,
                                          inside, &cancel).unwrap();
            assert_eq!(source.file, file);
            assert_eq!(source.line, line);
        }
        // The host should reload the index after changing an included file.
        fs::write(f.dir.join(part), "\\newpage\n% comment\n% comment\nRevised.").unwrap();
        preview(&f, 3);
        let moved = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                     part, 4, &cancel).unwrap();
        assert_eq!(moved.page, 2);
    }

    #[test]
    fn changed_margins_preserve_selection_and_source_navigation() {
        let root = "reports/layout.tex";
        let f = job(root, r"\documentclass[12pt]{article}
\usepackage[a4paper,margin=25mm]{geometry}
\savegeometry{normal}
\pagestyle{empty}
\begin{document}
\noindent Original
\newgeometry{top=40bp,bottom=72bp,left=130bp,right=86bp}
\noindent Changed
\loadgeometry{normal}
\noindent Restored
\end{document}");
        let doc = preview(&f, 3);
        let cancel = AtomicBool::new(false);
        for (index, line, word, x, y) in [
            (0, 6, "Original", 71., 83.),
            (1, 8, "Changed", 130., 52.),
            (2, 10, "Restored", 71., 83.),
        ] {
            assert!(read(&doc, index).contains(word));
            if env::var_os("BLOODTEX_TEST_EDITOR").is_none() {
                continue;
            }
            let point = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                         root, line, &cancel).unwrap();
            assert_eq!(point.page as u32, index + 1);
            assert!((point.x - x).abs() < 1.0, "unexpected left edge {}", point.x);
            assert!((point.y - y).abs() < 1.0, "unexpected baseline {}", point.y);
            let inside = synctex::PdfPosition { x: point.x + 3., y: point.y - 2., ..point };
            let source = synctex::reverse(&f.projects, &f.project, &f.toolchain,
                                          inside, &cancel).unwrap();
            assert_eq!(source.file, root);
            assert_eq!(source.line, line);
        }
    }

    #[test]
    fn failed_rebuild_has_a_source_link_and_no_stale_pdf() {
        let f = job("chapters/part one.tex",
            "\\documentclass{article}\n\\begin{document}\nOK\n\\end{document}");
        let _ = preview(&f, 1);
        fs::write(f.dir.join("chapters/part one.tex"),
            "\\documentclass{article}\n\\begin{document}\n\\BadControlXYZ\n\\end{document}").unwrap();
        let (result, retained) = run(&f);
        assert_ne!(result.exit_code, Some(0));
        assert!(result.pdf.is_none() && retained.is_none() && !f.output.join("main.pdf").exists());
        let link = result.log.lines().find_map(diagnostics::diagnostic_source).unwrap();
        assert_eq!(link.file, "chapters/part one.tex");
        assert_eq!(link.line, 3);
    }

    #[test]
    fn included_error_opens_the_editable_file() {
        let f = job("drafts/new version.tex", r"\documentclass{article}
\newcommand{\term}{expanded text}
\begin{document}
\input{shared/intro}
\end{document}");
        fs::create_dir_all(f.dir.join("shared")).unwrap();
        fs::write(f.dir.join("shared/intro.tex"), "One.\r\nTwo.\r\n\\term \\InvalidCommandXYZ\r\n").unwrap();
        let (result, retained) = run(&f);
        assert!(retained.is_none() && result.pdf.is_none());
        let location = result.log.lines().find_map(diagnostics::diagnostic_source).unwrap();
        assert_eq!(location.file, "shared/intro.tex");
        assert_eq!(location.line, 3);
    }

    #[test]
    fn local_and_cross_page_destinations() {
        let f = job("main.tex", r"\documentclass{article}
\usepackage{hyperref}
\begin{document}
\section{Alpha}\label{alpha}
Local \ref{alpha}, next \ref{beta}.
\newpage
\section{Beta}\label{beta}
Previous \ref{alpha}, local \ref{beta}.
\end{document}");
        let doc = preview(&f, 2);
        let links = links::retained_document_links(&doc).unwrap();
        for page in &links {
            for target in [0, 1] {
                assert!(page.iter().any(|link| link.target == links::LinkTarget::Page(target)), "{links:?}");
            }
        }
    }

    #[test]
    fn image_overlays_math_and_selection() {
        let f = job("main.tex", r"\documentclass{article}
\usepackage{amsmath,graphicx,tikz}
\usetikzlibrary{arrows.meta}
\begin{document}
\noindent Selectable text. $x^2+\alpha+\sqrt{a/b}$.
\begin{tikzpicture}
\draw[red,-{Stealth[length=4mm]}] (0,0) -- (3,1);
\node[fill=white,circle,draw] at (1,1) {Marker};
\end{tikzpicture}
\end{document}");
        let retained = preview(&f, 1);
        let content = read(&retained, 0);
        assert!(content.contains("Selectable") && content.contains("Marker"), "{content}");
    }

    #[cfg(windows)]
    #[test]
    fn scoped_font_features_keep_selection_and_source_positions() {
        let fonts = PathBuf::from(env::var_os("SystemRoot").unwrap()).join("Fonts");
        if !fonts.join("times.ttf").is_file() || !fonts.join("arial.ttf").is_file() {
            return;
        }
        let f = job("main.tex", r"\documentclass[12pt]{article}
\usepackage{fontspec}
\setmainfont{Times New Roman}
\newfontface\Label{Arial}
\begin{document}
\noindent AVATAR {\Label \textit{Töre}} Tail.\par
\noindent {\addfontfeatures{Scale=1.35,Color=173E91,LetterSpace=3}Waves} End.\par
\noindent {\addfontfeature{Kerning=Off}VA} Normal.
\end{document}");
        let doc = preview(&f, 1);
        let selection = read(&doc, 0);
        for word in ["AVATAR", "Töre", "Tail", "Waves", "End", "Normal"] {
            assert_eq!(selection.matches(word).count(), 1, "{selection}");
        }
        if env::var_os("BLOODTEX_TEST_EDITOR").is_none() {
            return;
        }
        let cancel = AtomicBool::new(false);
        for line in 6..=8 {
            let point = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                         "main.tex", line, &cancel).unwrap();
            assert_eq!(point.page, 1);
            let inside = synctex::PdfPosition { x: point.x + 3., y: point.y - 2., ..point };
            let source = synctex::reverse(&f.projects, &f.project, &f.toolchain,
                                          inside, &cancel).unwrap();
            assert_eq!(source.file, "main.tex");
            assert_eq!(source.line, line);
        }
    }

    #[cfg(windows)]
    #[test]
    fn fontspec_fallback_keeps_logical_text_in_selection() {
        let root = PathBuf::from(env::var_os("SystemRoot").unwrap()).join("Fonts");
        if !root.join("ARIALUNI.TTF").is_file() { return; }
        let f = job("main.tex", r"\documentclass{article}
\usepackage{fontspec}
\setmainfont{Times New Roman}
\begin{document}
\noindent Mixed café. \textit{中文} हिन्दी दुनिया.
\end{document}");
        let doc = preview(&f, 1);
        let selection = read(&doc, 0);
        for word in ["café", "中文", "हिन्दी", "दुनिया"] {
            assert_eq!(selection.matches(word).count(), 1, "{selection}");
        }
    }

    #[test]
    fn multipage_vector_figure_in_preview() {
        let plot = job("plot.tex", r"\documentclass{article}
\usepackage{tikz,hyperref}
\pagestyle{empty}
\begin{document}
Discarded\newpage
\noindent SelectedChart \href{https://example.org/}{sample}
\begin{tikzpicture}\draw[blue,->] (0,0) -- (3,1);\end{tikzpicture}
\end{document}");
        let figure = preview(&plot, 2);
        let host = job("paper.tex", r"\documentclass{article}
\usepackage{graphicx}\pagestyle{empty}
\begin{document}
\includegraphics[page=2,width=256bp]{chart}
\end{document}");
        fs::write(host.dir.join("chart.pdf"), figure.pdf_data().unwrap()).unwrap();
        let doc = preview(&host, 1);
        let text = read(&doc, 0);
        assert!(text.contains("SelectedChart") && !text.contains("Discarded"), "{text}");
        assert!(links::retained_document_links(&doc).unwrap()[0].is_empty());
    }

    fn write_tile(f: &Fixture) {
        // A three-by-two RGBA tile with three different opacities.
        let png: &[u8] = &[
            137, 80, 78, 71, 13, 10, 26, 10, 0, 0, 0, 13, 73, 72, 68, 82,
            0, 0, 0, 3, 0, 0, 0, 2, 8, 6, 0, 0, 0, 157, 116, 102,
            26, 0, 0, 0, 24, 73, 68, 65, 84, 120, 156, 99, 248, 207, 192, 112,
            128, 129, 225, 127, 3, 67, 67, 3, 144, 66, 226, 0, 0, 114, 156, 8,
            125, 231, 80, 140, 73, 0, 0, 0, 0, 73, 69, 78, 68, 174, 66, 96,
            130,
        ];
        fs::write(f.dir.join("tile.png"), png).unwrap();
    }

    #[test]
    fn fixed_figure_caption_and_frame_navigation() {
        let f = job("main.tex", r"\documentclass[12pt]{article}
\usepackage[margin=1in]{geometry}
\usepackage{graphicx,float}
\begin{document}
\begin{figure}[H]
\centering
\fbox{\begin{minipage}[c][1in][c]{.42\linewidth}
\centering
\includegraphics[height=30bp,width=60bp]{tile.png}\\[2pt]
FirstPanel
\end{minipage}}\hfill
\fbox{\begin{minipage}[c][1in][c]{.42\linewidth}
\centering
\includegraphics[height=30bp,width=60bp]{tile.png}\\[2pt]
LastPanel
\end{minipage}}
\caption{Comparison of the samples.}
\end{figure}
\subsection{Results}
The plate is ready.
\end{document}");
        write_tile(&f);
        let doc = preview(&f, 1);
        let selected = read(&doc, 0);
        for word in ["FirstPanel", "LastPanel", "Comparison", "Results"] {
            assert_eq!(selected.matches(word).count(), 1, "{selected}");
        }
        if env::var_os("BLOODTEX_TEST_EDITOR").is_none() { return; }
        let cancel = AtomicBool::new(false);
        for line in [9, 10, 14, 15, 17, 20] {
            let point = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                         "main.tex", line, &cancel).unwrap();
            assert_eq!(point.page, 1);
            if line == 9 || line == 10 { assert!(point.x < 306., "{line}"); }
            if line == 14 || line == 15 { assert!(point.x > 306., "{line}"); }
            let inside = synctex::PdfPosition { x: point.x + 3., y: point.y - 2., ..point };
            let source = synctex::reverse(&f.projects, &f.project, &f.toolchain,
                                          inside, &cancel).unwrap();
            assert_eq!(source.file, "main.tex");
            assert_eq!(source.line, line);
        }
    }

    #[test]
    fn transparent_tile_and_overlay_hit_testing() {
        let f = job("main.tex", r"\documentclass{article}
\usepackage{graphicx,tikz}
\begin{document}
\begin{tikzpicture}
\node[anchor=south west,inner sep=0] at (0,0) {\includegraphics[width=3in]{tile.png}};
\foreach \x/\n in {1/1,3/2,5/3}
    \node[draw,circle,fill=white] at (\x,3) {\n};
\foreach \x/\n in {1/4,3/5,5/6}
    \node[draw,circle,fill=white] at (\x,1) {\n};
\end{tikzpicture}
\end{document}");
        write_tile(&f);
        let doc = preview(&f, 1);
        let text = read(&doc, 0);
        for digit in '1'..='6' { assert!(text.contains(digit), "{text}"); }
        if env::var_os("BLOODTEX_TEST_EDITOR").is_none() { return; }
        let cancel = AtomicBool::new(false);
        for line in [5, 7, 9] {
            let point = synctex::forward(&f.projects, &f.project, &f.toolchain,
                                         "main.tex", line, &cancel).unwrap();
            assert_eq!(point.page, 1);
            let copies = if line == 5 { 1 } else { 3 };
            for k in 0..copies {
                let inside = synctex::PdfPosition {
                    page: 1,
                    x: point.x + 1. + f64::from(k) * 2. * 72. / 2.54,
                    y: point.y - 2.,
                };
                let source = synctex::reverse(&f.projects, &f.project, &f.toolchain,
                                              inside, &cancel).unwrap();
                assert_eq!(source.file, "main.tex");
                assert_eq!(source.line, line);
            }
        }
    }

    // Exercise the Windows.Data.Pdf backend used by Refract, without the
    // desktop UI. Keep this confined to a native worker with a WinRT MTA.
    #[cfg(windows)]
    fn render_windows(bytes: &[u8], pages: usize) -> windows::core::Result<()> {
        use windows::{
            Data::Pdf::{PdfDocument, PdfPageRenderOptions},
            Graphics::Imaging::BitmapEncoder,
            Storage::Streams::{DataReader, DataWriter, InMemoryRandomAccessStream},
            Win32::System::WinRT::{RO_INIT_MULTITHREADED, RoInitialize, RoUninitialize},
        };
        struct Apartment;
        impl Drop for Apartment {
            fn drop(&mut self) { unsafe { RoUninitialize() } }
        }
        unsafe { RoInitialize(RO_INIT_MULTITHREADED) }?;
        let _apartment = Apartment;
        let source = InMemoryRandomAccessStream::new()?;
        let writer = DataWriter::CreateDataWriter(&source.GetOutputStreamAt(0)?)?;
        writer.WriteBytes(bytes)?;
        assert_eq!(writer.StoreAsync()?.get()? as usize, bytes.len());
        writer.DetachStream()?;
        source.Seek(0)?;
        let pdf = PdfDocument::LoadFromStreamAsync(&source)?.get()?;
        assert_eq!(pdf.PageCount()? as usize, pages);
        for i in 0..pages {
            let page = pdf.GetPage(i as u32)?;
            let size = page.Size()?;
            assert!(size.Width > 0.0 && size.Height > 0.0);
            let stream = InMemoryRandomAccessStream::new()?;
            let opts = PdfPageRenderOptions::new()?;
            let w = 480;
            let h = (size.Height * w as f32 / size.Width).round() as u32;
            opts.SetDestinationWidth(w)?;
            opts.SetDestinationHeight(h)?;
            opts.SetBitmapEncoderId(BitmapEncoder::BmpEncoderId()?)?;
            page.RenderWithOptionsToStreamAsync(&stream, &opts)?.get()?;
            let length = stream.Size()?;
            assert!((54..=32_000_000).contains(&length));
            let reader = DataReader::CreateDataReader(&stream.GetInputStreamAt(0)?)?;
            assert_eq!(reader.LoadAsync(length as u32)?.get()? as u64, length);
            let mut bitmap = vec![0u8; length as usize];
            reader.ReadBytes(&mut bitmap)?;
            assert_eq!(&bitmap[..2], b"BM");
            let start = u32::from_le_bytes(bitmap[10..14].try_into().unwrap()) as usize;
            assert!(start < bitmap.len());
            // Some projects intentionally include an empty page.
            if i == 0 { assert!(bitmap[start..].iter().any(|channel| *channel < 160)); }
        }
        Ok(())
    }

    fn copy_sources(source: &Path, dir: &Path) {
        for entry in source.read_dir().unwrap() {
            let file = entry.unwrap();
            let name = file.file_name();
            let target = dir.join(&name);
            let kind = file.file_type().unwrap();
            if name.to_string_lossy().starts_with('.') || kind.is_symlink() { continue; }
            if kind.is_dir() {
                fs::create_dir_all(&target).unwrap();
                copy_sources(&file.path(), &target);
            } else if kind.is_file() {
                fs::copy(file.path(), target).unwrap();
            }
        }
    }

    #[test]
    #[ignore = "requires a sample project provided to verify_refract.py"]
    fn project_in_host_preview() {
        let main = PathBuf::from(env::var_os("BLOODTEX_TEST_ROOT").unwrap());
        let pages: usize = env::var("BLOODTEX_TEST_PAGES").unwrap().parse().unwrap();
        let f = job(main.file_name().unwrap().to_str().unwrap(), "");
        copy_sources(main.parent().unwrap(), &f.dir);
        let doc = preview(&f, pages);
        let mut n = 0;
        for index in 0..pages { n += read(&doc, index as u32).len(); }
        assert!(n > 0);
        let resolved = links::retained_document_links(&doc).unwrap();
        let links: usize = resolved.iter().map(Vec::len).sum();
        let pdf = hayro_syntax::Pdf::new(doc.pdf_data().unwrap()).unwrap();
        for (idx, page) in pdf.pages().iter().enumerate() {
            use hayro_syntax::object::{Array, Dict};
            if let Some(raw) = page.raw().get::<Array<'_>>("Annots") {
                let count = raw.iter::<Dict<'_>>().count();
                if count != resolved[idx].len() {
                    eprintln!("Page {} has {} annotations, host resolved {} links",
                        idx + 1, count, resolved[idx].len());
                }
            }
        }
        eprintln!("Received {pages} pages, {n} bytes of selectable text and {links} links");
    }

}
