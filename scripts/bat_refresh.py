#!/usr/bin/env python3
"""Populate the BaT-sourced cars in data.json from real Bring a Trailer SOLD history.

The original five cars on this dashboard are driven by Cars.com ASKING medians
(scripts/refresh.py). The cars added 2026-08 are driven by BaT SOLD prints
instead, which is a stronger source: actual transactions, roughly twelve years
deep, and filterable down to the exact spec and mileage band you would buy.

Each entry below carries the filter that defines the car. Two of them matter a
lot and are easy to get wrong:

  * the driven series - the appreciation on several of these lives almost
    entirely in garage queens, so a second series keeps only cars with 30-50k
    miles on the odometer as each LISTING PAGE states it (titles name mileage
    mostly when it is low, so a title-based filter missed most driven cars).
    Readings are cached in scripts/odometer_cache.json, so each run fetches only
    listings it has not seen.
  * `any_of` - `parse_sold` ANDs its include list, but "manual" means
    "5-speed OR 6-speed". Each alternative is run separately and the results
    merged on listing URL.

Stdlib only. Run by .github/workflows/refresh.yml alongside refresh.py.
"""
import json
import math
import os
import re
import statistics
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from bat_history import _get as bat_get  # noqa: E402
from bat_history import (fetch_all_completed, parse_sold, annual_medians, cagr,  # noqa: E402
                         listing_odometer, listing_details, odometer_from_details)
import forum_asks  # noqa: E402
import valuation  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data.json")

# Odometer band for the "driven" series: cars that have been used, without the
# high-mileage discount 60k+ examples carry. Read from each listing page.
DRIVEN_BAND = (30000, 50000)

# Listing-page odometer readings, keyed by listing URL. Committed by CI with
# data.json so a run only fetches new listings. A null value means the page
# states no mileage (TMU) and is not re-fetched.
ODO_CACHE = os.path.join(ROOT, "scripts", "odometer_cache.json")
SALES_JSON = os.path.join(ROOT, "sales.json")      # every sale + mileage lines, for the page's date/mileage graph
# Equipment flags read from each listing page's Listing Details, for cars whose
# spec turns on options BaT titles do not always name (the Z06's high wing).
# Keyed by listing URL -> list of matched page_exclude patterns ([] = clean).
# Committed by CI alongside the odometer cache.
FLAGS_CACHE = os.path.join(ROOT, "scripts", "listing_flags_cache.json")
# New listing pages fetched per run at most; the rest wait for the next run.
ODO_FETCH_CAP = int(os.environ.get("ODO_FETCH_CAP", "400"))

BAT_CARS = {
    "Acura NSX (NA2 manual)": {
        "value_min_miles": 40000,
        "url": "https://bringatrailer.com/acura/nsx/",
        "color": "#C8102E",
        "blurb": "Pre-facelift NA2, 1997-2001, six-speed, coupe and targa.",
        "spec": {"include": ["nsx"], "exclude": ["conversion"],
                 "year_min": 1997, "year_max": 2001, "lo": 30000, "hi": 500000},
        "any_of": ["5-speed", "6-speed"],
        "maint": 3,
    },
    "Ferrari 360 (gated manual)": {
        "url": "https://bringatrailer.com/ferrari/360/",
        "color": "#E24B4A",
        "blurb": "Gated six-speed only - the F1 cars are a different market.",
        "spec": {"include": ["6-speed"], "exclude": ["challenge stradale", "conversion"],
                 "lo": 40000, "hi": 500000},
        "maint": 6,
    },
    "Audi R8 gen1 V10 (gated)": {
        "url": "https://bringatrailer.com/audi/r8-v10-type-42/",
        "color": "#B01E28",
        "blurb": "Type 42 V10 coupe, gated six-speed, 2009-2015.",
        "spec": {"include": ["6-speed"],
                 "exclude": ["spyder", "convertible", "conversion", "tronic"],
                 "year_min": 2009, "year_max": 2015, "lo": 40000, "hi": 400000},
        "maint": 5,
    },
    "Corvette split-window (1963)": {
        # Off the dashboards at his request (2026-10-07); still scraped so its
        # appreciation.csv column holds position for the WEEKEND CAR VERDICT sheet.
        "dashboard": False,
        "url": "https://bringatrailer.com/chevrolet/c2-corvette/",
        "color": "#2E6DB4",
        "blurb": "1963 coupe only - the one-year split rear window.",
        "spec": {"include": ["1963"], "exclude": ["convertible", "roadster"],
                 "lo": 40000, "hi": 1200000},
        "maint": 3,
    },
    "Porsche 997.2 Turbo S": {
        # BaT split the Turbo S off its 997 Turbo model page (2026-10): the old
        # /porsche/997-turbo/ now returns a single Turbo S sale, so every refresh
        # logged "only 1 comps, skipped" and the 5y/10y CAGR cells went blank.
        "url": "https://bringatrailer.com/porsche/997-911-turbo-s/",
        "color": "#185FA5",
        "blurb": "997.2 Turbo S coupe, 2010-2013 - the owned-car benchmark.",
        "spec": {"include": ["turbo s"], "exclude": ["cabriolet", "convertible"],
                 "year_min": 2010, "year_max": 2013, "lo": 60000, "hi": 400000},
        "maint": 3,
    },
    "Ferrari 328 GTS/GTB": {
        "url": "https://bringatrailer.com/ferrari/328/",
        "color": "#D94F3D",
        "blurb": "328 GTB and GTS, 1986-1989 - the last of the carburettor-era shape.",
        "spec": {"exclude": ["308"], "year_min": 1985, "year_max": 1990,
                 "lo": 40000, "hi": 500000},
        "maint": 5,
    },
    "Alfa Romeo GTV 1750/2000": {
        "url": "https://bringatrailer.com/alfa-romeo/gtv/",
        "color": "#A6192E",
        "blurb": "105-series 1750 and 2000 GTV, 1967-1976 - the Bertone coupe.",
        "spec": {"include": ["gtv"], "exclude": ["gtv6", "gtv-6", "spider", "junior"],
                 "year_min": 1967, "year_max": 1976, "lo": 12000, "hi": 250000},
        "maint": 2,
    },
    "Porsche Singer 911": {
        "url": "https://bringatrailer.com/porsche/singer/",
        "color": "#C9A227",
        "blurb": "Singer-reimagined 964 - a different market to everything else here.",
        "spec": {"lo": 250000, "hi": 3500000},
        "maint": 8,
    },
    "Volvo P1800 (1800 family)": {
        # Off the dashboards at his request (2026-10-07); still scraped so its
        # appreciation.csv column holds position for the WEEKEND CAR VERDICT sheet.
        "dashboard": False,
        "url": "https://bringatrailer.com/volvo/1800/",
        "color": "#4A7C59",
        "blurb": "1800 family incl. the ES shooting brake.",
        "spec": {"lo": 8000, "hi": 150000},
        "maint": 2,
    },
    # BaT files the Dino under /ferrari/dino/ -- there is no 246-specific model
    # page. That page is unusually full of memorabilia (manuals, jacks, tool
    # kits, illuminated signs, a transaxle), all of which parse as SOLD. They
    # top out at $20,500 and no real car has sold below $200k, so the $100k
    # floor separates them cleanly. "206" cars are a rarer, different market and
    # fall out on the `246` include; the $1.1M V8-powered "Evo 3.6" restomod is
    # excluded by name because it is not a stock Dino at all.
    "Ferrari Dino 246 GT/GTS": {
        "url": "https://bringatrailer.com/ferrari/dino/",
        "color": "#E2703A",
        "blurb": "246 GT and GTS, 1969-1974 - the V6 junior Ferrari, badged Dino.",
        "spec": {"include": ["246"],
                 # 2026: two more engine-swapped cars sold as 246s - a "Turbocharged
                 # Quattrovalvole-Powered" GT ($305k) and a "Modified ... 24-Valve"
                 # GTS - and BaT's title used an en dash, so "v8-powered" missed it.
                 "exclude": ["v8-powered", "quattrovalvole", "modified", "24-valve", "replica", "kit car"],
                 "year_min": 1969, "year_max": 1974,
                 "lo": 100000, "hi": 900000},
        "maint": 7,
    },
    # APPEND new cars here, never insert. CSV_FIRST pins only the first four
    # columns (L-O); every car after that takes its appreciation.csv column from
    # this dict's order, and the WEEKEND CAR VERDICT sheet charts R2:R14 -- the
    # Alfa GTV -- by position, not by name. Inserting above it silently repoints
    # that series at whatever lands in R instead.
    # BaT files every Evora generation on one page, so "evora gt" alone also
    # catches the 2014 Evora GTS and two race cars (a GTN and a GT4 Cup). Those
    # three names plus a $60k floor leave only the 2020-21 US-market GT, whose
    # cheapest real sale was $73.5k. No driven series: one sale in the 30-50k
    # band, so it falls back to all-comps with a dagger like the Dino.
    "Lotus Evora GT (2020-21)": {
        "url": "https://bringatrailer.com/lotus/evora/",
        "color": "#00915A",
        "blurb": "Final US Evora, 2020-2021 - supercharged V6, manual and auto.",
        "spec": {"include": ["evora gt"], "exclude": ["gts", "gtn", "gt4"],
                 "year_min": 2020, "year_max": 2021, "lo": 60000, "hi": 250000},
        "maint": 3,
    },
    # Every Emira that has sold on BaT so far is the V6 (supercharged Toyota 2GR),
    # almost all of them First Edition 6-speeds. Three of those titles omit "V6",
    # so an include on it would drop real cars — the i4 / Turbo SE is excluded by
    # name instead, as a guard for when those start trading. Only two years of
    # price history, so isThin() flags it until 2027; that is honest for a car
    # this new and is exactly what the guard is for.
    "Lotus Emira V6 (2024-25)": {
        "url": "https://bringatrailer.com/lotus/emira/",
        "color": "#0FA3A3",
        "blurb": "Supercharged Toyota V6, six-speed - the last analogue Lotus.",
        "spec": {"exclude": ["i4", "turbo se"],
                 "year_min": 2023, "year_max": 2026, "lo": 50000, "hi": 250000},
        "maint": 3,
    },
    # Every 550 Maranello was a gated six-speed - the F1 box arrived with the
    # 575M in 2002 - so no transmission include is needed. The model page is
    # mostly Schedoni luggage, wheels, engines and exhausts, which all parse as
    # SOLD and top out at $39k against a $83k cheapest real car, hence the $60k
    # floor. The Barchetta shares the page but is a 448-car roadster trading at
    # 3-5x, so it is excluded by name. Kilometer-odometer cars stay in all-comps
    # and drop out of the driven series, same as every other car here.
    "Ferrari 550 Maranello": {
        "url": "https://bringatrailer.com/ferrari/550-maranello/",
        "color": "#7A8490",
        "blurb": "1996-2001 front-engined V12 coupe, gated six-speed - every one a manual.",
        "spec": {"include": ["550 maranello"], "exclude": ["barchetta", "575"],
                 "year_min": 1996, "year_max": 2001, "lo": 60000, "hi": 900000},
        "maint": 6,
    },
    # F355: manual only, like the 360. BaT titles every manual "6-Speed"; the
    # untitled late cars are nearly all F1, so 6-speed is required and F1 is
    # excluded by name. Challenge race cars (and their seats, wheels and signs)
    # share the page and are excluded, as are luggage/exhausts via the $60k floor.
    # One manual coupe is titled "355 GTB" rather than Berlinetta, hence any_of.
    # The soft-top Spider is left out: he asked for the coupe and the targa.
    # "6-Speed Conversion" = an F1 car converted to manual after the fact - not a
    # factory gated car, and it trades differently, so it is excluded here and
    # on the 360, matching the NSX and R8 filters.
    "Ferrari F355 Berlinetta (gated manual)": {
        "url": "https://bringatrailer.com/ferrari/f355/",
        "color": "#E8B100",
        "blurb": "Gated six-speed coupe, 1995-1999 - the F1 paddle cars are a different market.",
        "spec": {"include": ["6-speed"], "exclude": ["challenge", "spider", "gts", "f1", "conversion"],
                 "year_min": 1995, "year_max": 1999, "lo": 60000, "hi": 600000},
        "any_of": ["berlinetta", "355 gtb"],
        "maint": 7,
    },
    "Ferrari F355 GTS (gated manual)": {
        "url": "https://bringatrailer.com/ferrari/f355/",
        "color": "#A0522D",
        "blurb": "Targa-top GTS, gated six-speed, 1995-1999 - the lift-out roof, not the Spider.",
        "spec": {"include": ["gts", "6-speed"], "exclude": ["challenge", "spider", "f1", "conversion"],
                 "year_min": 1995, "year_max": 1999, "lo": 60000, "hi": 600000},
        "maint": 7,
    },
    # Only 1,270 were built and they change hands a handful of times a year, so
    # the whole BaT history is 14 sold comps deep - thin by this page's
    # standards, and flagged as such until the pools fill out. The model page
    # also carries posters, models and a steering wheel, all of which parse as
    # SOLD; the $300k floor clears them, and no real car has sold below $1.1M.
    # One sale in the 30-50k band - most are under 10k - so there is no
    # driven series and it falls back to all comps with a dagger, like the Dino.
    "Porsche Carrera GT": {
        "url": "https://bringatrailer.com/porsche/carrera-gt/",
        "color": "#3B4A5A",
        "blurb": "2004-2006 Le Mans-derived 5.7 V10, six-speed - 1,270 built, and only 14 BaT sales ever, so the pre-2022 years are interpolated.",
        "spec": {"include": ["carrera gt"], "exclude": ["replica", "kit car", "poster"],
                 "year_min": 2003, "year_max": 2007, "lo": 300000, "hi": 3000000},
        "maint": 12,
    },
    # BaT files the 2017-2022 car on its own page, so /ford/gt/ is all
    # first-generation - the year bounds keep it that way if that ever changes.
    # The page is unusually full of parts: BBS wheels, doors, bodywork, three
    # loose engines, an engine-and-transaxle and a 1:1 wooden display model, all
    # of which parse as SOLD. They top out at $151k against a $210k cheapest real
    # car, so the $175k floor separates them cleanly. Six modified cars
    # (Whipple-supercharged, Hennessey GT850, two twin-turbo builds) are excluded
    # by name: they trade on their own terms, above and below stock. Heritage
    # Editions stay in - a factory edition, not a modification. Five sales in the
    # 30-50k band but too few per year for a window, so no driven series and it falls back to all
    # comps with a dagger, like the Dino and the Carrera GT.
    "Ford GT (2005-2006)": {
        "url": "https://bringatrailer.com/ford/gt/",
        "color": "#00A3E0",
        "blurb": "Supercharged 5.4 V8, six-speed - the Le Mans homage, 4,038 built.",
        "spec": {"include": ["ford gt"],
                 "exclude": ["gt40", "replica", "whipple", "hennessey", "twin-turbo", "modified"],
                 "year_min": 2004, "year_max": 2007, "lo": 175000, "hi": 3000000},
        "maint": 3,
    },
    # Gen 5 Viper, the road trims only: GTS (2013-17) and GT (2015-17), both
    # with the two-mode Bilstein dampers owners pick for street use. Excluded:
    # the ACR (as asked), the stiffer track-first TA, the bare-suspension base
    # SRT, and the custom-order GTC (often GTS-spec, but sold as one-offs at a
    # premium). Every Gen 5 is a 6MT, so no gearbox include. BaT lists all Viper
    # generations on one page; years and a $60k floor drop older cars, crate
    # V10s and parts, and "prefix" / "9.0l" drops the big-block engine swaps.
    "Dodge Viper GTS/GT (Gen 5)": {
        "url": "https://bringatrailer.com/dodge/viper/",
        "color": "#6A2C91",
        "blurb": "2013-17 GTS and GT - 8.4 V10, six-speed, two-mode dampers; the road trims, not the ACR.",
        "spec": {"exclude": ["acr", "gtc", "gts-r", "ta 1.0", "ta 2.0", "prefix", "9.0l", "engine",
                             "twin-turbo", "conversion"],
                 "year_min": 2013, "year_max": 2017, "lo": 60000, "hi": 400000},
        "any_of": ["gts", "viper gt", "srt gt"],
        "maint": 3,
    },
    # Murciélago Roadster, one entry per generation and e-gear only. BaT's
    # Murciélago page mixes three populations that must not share a median:
    # e-gear cars ($120k-$425k), factory six-speeds ($345k-$580k) and six-speed
    # conversions ($650k-$780k). The six-speeds are all 2025-26 sales, so they
    # have no history to build a window from; the 2004-06 6.2 car and the
    # 2007-10 LP640 also sit ~$160k apart, and pooling them read as ~25%/yr of
    # "growth" that was only the mix moving from 6.2s to LP640s. The LP650-4
    # (50 built) has one BaT sale - too thin for a series.
    "Lamborghini Murcielago Roadster 6.2 (e-gear)": {
        "url": "https://bringatrailer.com/lamborghini/murcielago/",
        "color": "#E8A317",
        "blurb": "2004-06 6.2 V12 roadster with the e-gear single-clutch automated manual - 435 roadsters built across all gearboxes.",
        "spec": {"include": ["roadster"],
                 "exclude": ["lp640", "lp 640", "lp650", "6-speed", "conversion", "replica", "kit car"],
                 "year_min": 2004, "year_max": 2006, "lo": 80000, "hi": 600000},
        "maint": 8,
    },
    "Lamborghini Murcielago LP640 Roadster (e-gear)": {
        "url": "https://bringatrailer.com/lamborghini/murcielago/",
        "color": "#6FA51E",
        "blurb": "2007-10 6.5 V12 LP640 roadster with e-gear - about 414 built across all gearboxes.",
        "spec": {"include": ["lp640", "roadster"],
                 "exclude": ["lp650", "6-speed", "conversion", "replica", "kit car"],
                 "year_min": 2007, "year_max": 2010, "lo": 150000, "hi": 1500000},
        "maint": 8,
    },
    # Coupes, split the same way. The 6.2 coupe is the one Murcielago where the
    # factory six-speed is common, so it gets its own series; e-gear 6.2s sell
    # for roughly half. Thin trims are excluded and priced in the sheet instead:
    # 40th Anniversary (50 built), LP640 Versace, LP640 six-speed, LP670-4 SV,
    # plus "Modified" and RWD-converted cars that are not like-for-like.
    "Lamborghini Murcielago 6.2 Coupe (6-speed)": {
        "url": "https://bringatrailer.com/lamborghini/murcielago/",
        "color": "#D35400",
        "blurb": "2002-06 6.2 V12 coupe with the factory gated six-speed - the manual Murcielago that actually trades.",
        "spec": {"include": ["6-speed"], "exclude": ["roadster", "lp640", "lp 640", "lp670", "superveloce", "40th", "anniversary", "versace", "conversion", "modified", "rwd", "engine", "replica", "kit car"],
                 "year_min": 2001, "year_max": 2006, "lo": 120000, "hi": 1500000},
        "maint": 8,
    },
    "Lamborghini Murcielago 6.2 Coupe (e-gear)": {
        "url": "https://bringatrailer.com/lamborghini/murcielago/",
        "color": "#8E5B2A",
        "blurb": "2002-06 6.2 V12 coupe with e-gear - the cheapest way into a Murcielago.",
        "spec": {"exclude": ["roadster", "lp640", "lp 640", "lp670", "superveloce", "40th", "anniversary", "versace", "conversion", "modified", "rwd", "engine", "replica", "kit car", "6-speed"],
                 "year_min": 2001, "year_max": 2006, "lo": 100000, "hi": 1000000},
        "maint": 8,
    },
    "Lamborghini Murcielago LP640 Coupe (e-gear)": {
        "url": "https://bringatrailer.com/lamborghini/murcielago/",
        "color": "#2E7D32",
        "blurb": "2007-10 6.5 V12 LP640 coupe with e-gear; excludes the Versace, the SV and six-speeds.",
        "spec": {"include": ["lp640"],
                 "exclude": ["roadster", "6-speed", "conversion", "versace", "modified", "rwd",
                             "lp670", "superveloce", "engine", "replica"],
                 "year_min": 2007, "year_max": 2010, "lo": 150000, "hi": 1500000},
        "maint": 8,
    },
    # 458 Spider, the folding-hardtop car. BaT files the Italia, Spider,
    # Speciale and Speciale A on one /ferrari/458/ page, so "spider" picks the
    # body and the Speciale A (Aperta) is excluded by name - it trades at 2-3x.
    # Every 458 is a seven-speed DCT, so no gearbox filter. The $120k floor
    # clears wheels, seats and other parts that parse as SOLD; the cheapest
    # real Spider has been $156k. Unlike the Italia above (a Cars.com asking
    # median), this is a BaT sold series. Ferrari never published a Spider total
    # and the f-register list has no count, so PRODUCTION carries an estimate.
    "Ferrari 458 Spider": {
        "value_min_miles": 30000,
        "url": "https://bringatrailer.com/ferrari/458/",
        "color": "#B22222",
        "blurb": "2012-2015 folding-hardtop 458 - 4.5 flat-plane V8 to 9,000 rpm, DCT only.",
        "spec": {"include": ["spider"], "exclude": ["speciale", "aperta", "replica", "kit car"],
                 "year_min": 2011, "year_max": 2015, "lo": 120000, "hi": 1500000},
        "maint": 5,
    },
    # C8 Corvette Z06, the car he would actually buy: used, 30k+ miles, NO Z07
    # Performance Package and NO high wing; coupe or convertible. BaT has its
    # own /corvette-c8-z06/ page, so the ZR1 / E-Ray / Stingray never appear,
    # but they are excluded by name as a guard. Titles say "Z07" when the car
    # has it, which the title exclude catches; the high wing (part of the Carbon
    # Aero Package, orderable without Z07) and the 2025+ "Ultimate Performance
    # Package" name for Z07 are only in the listing page's Listing Details, so
    # page_exclude reads those (cached in listing_flags_cache.json). The plain
    # "Rear Spoiler" / "Low-Profile Spoiler" lines are the standard Z06 spoiler
    # and stay in. A page that cannot be read is left out for that run.
    #
    # New model: the Z06 launched as MY2023 (first deliveries late 2022, first
    # BaT sale Jul 2023), so first_my blanks 2020-22 in `hist` instead of
    # copying the 2023 median backwards, and the 5-yr column falls back to the
    # longest pooled window there is (~2.5 yrs, flagged thin by the page).
    #
    # Mileage: no Z06 has sold on BaT with 30k+ miles yet (Nov 2026: the clean
    # pool's median odometer is ~750 mi, max 14k), so when fewer than RECENT_MIN
    # 30k+ sales exist the value widens to the latest all-mileage sales x
    # mileage_adj. Calibrated on Cars.com 2026-11-07 (all used Z06s, n=573): 30k+
    # asking median $98.6k (n=4, ~35k mi) / under-5k-mile median $121.9k (n=319)
    # = 0.81; the 15-30k band (n=38, ~19k mi) read 0.88. Adopted 0.82. Once three
    # 30k+ sales exist inside the recent window they set the value directly.
    #
    # Projection: a depreciating new model, not a collector curve, so the
    # bear/base/bull rates are fixed below rather than damped off a 5-yr window
    # it does not have. Observed BaT non-Z07 medians fell ~$176k (2023, dealer
    # markups) -> ~$132k (2024) -> ~$115k (2025) -> ~$110k (2026), slowing to
    # roughly -4 to -8%/yr. Base -6%/yr continues that easing; bear -10%/yr (miles
    # keep accruing, discounted new 2026-27 Z06s at ~$113k and the ZR1 above
    # it); bull -2%/yr (flattens out the way the C6/C7 Z06 did at 5-6 years,
    # helped by the flat-plane LT6 being the last NA V8 of its kind).
    "Chevrolet Corvette C8 Z06 (no Z07/wing)": {
        "value_min_miles": 30000,
        "mileage_adj": 0.82,
        # Asking prices blended into the value, half weight against the BaT
        # figure: Cars.com (scripts/refresh.py, `asking_pts`) plus the
        # CorvetteForum classifieds (scripts/forum_asks.py). Each ask is put on
        # the 30k-mile basis by ask_mile_factor() and then x ask_haircut, the
        # ask-to-sold ratio: BaT's latest non-Z07 sales ($105k, ~1-2k mi) over
        # Cars.com's under-5k-mile asks ($121.9k) = 0.86, 2026-11-07.
        "ask_haircut": 0.86,
        "forum": True,
        "first_my": 2023,
        "pin_plot": True,
        "cagr": {"bear": -0.10, "base": -0.06, "bull": -0.02},
        "note": ("New model, launched MY2023 - no 2020-22 values exist, so those years are blank and "
                 "the chart index starts at 2023. Every year is BaT sold medians for non-Z07, no-wing "
                 "cars (listing-page check) x 0.82 to a 30k-mile basis - BaT has no 30k+ Z06 sales yet; 0.82 is "
                 "Cars.com's 30k+ vs under-5k-mile asking ratio (2026-11-07). The adopted 2026 value is half that "
                 "BaT figure and half the asking evidence - Cars.com plus CorvetteForum classifieds asks, each "
                 "scaled to 30k miles and x 0.86 for ask-to-sold. Projection is depreciation, not appreciation: "
                 "base -6%/yr, bear -10%, bull -2%."),
        "url": "https://bringatrailer.com/chevrolet/corvette-c8-z06/",
        "color": "#E0218A",
        "blurb": "2023-on C8 Z06, flat-plane 5.5 LT6, coupe or convertible - used, 30k+ miles, no Z07 package and no high wing. Launched MY2023 (base MSRP $106,395 coupe), so there is no 2020-22 history.",
        "spec": {"include": ["z06"],
                 "exclude": ["z07", "zr1", "e-ray", "stingray", "replica"],
                 "year_min": 2023, "year_max": 2028, "lo": 60000, "hi": 400000},
        "page_exclude": [r"\bZ07\b", r"ultimate performance", r"aero (package|kit)",
                         r"high[- ]?wing", r"\bwing\b"],
        "maint": 3,
    },
    # Huracan EVO RWD, coupe and Spyder as separate series (added 2026-12-15 at
    # his ask). BaT titles these "2021 Lamborghini Huracan EVO RWD Coupe" /
    # "... EVO RWD Spyder". BaT spells the model page /lamborghini/huaracan/
    # (found from its Lamborghini make page, 2026-12-15). "evo" + "rwd" picks the car and the body word splits it. That drops the
    # AWD EVO, the earlier LP580-2 RWD (no "EVO"), Tecnica, STO, Sterrato and
    # Performante by construction; the Super Trofeo EVO race car is excluded by
    # name as a guard. The $120k floor clears wheels and parts. Built MY2020-24
    # (the Spyder followed the coupe in 2020), so no year before 2020 exists.
    # The projection uses the default damped 5-yr rate (capped at -6%/yr).
    "Lamborghini Huracan EVO RWD Coupe": {
        "url": "https://bringatrailer.com/lamborghini/huaracan/",
        "color": "#9ACD32",
        "blurb": "2020-24 Huracan EVO RWD coupe - 5.2 V10, 610 hp, rear-drive, seven-speed DCT.",
        "spec": {"include": ["evo", "rwd"],
                 "exclude": ["spyder", "spider", "trofeo", "replica", "kit car"],
                 "year_min": 2020, "year_max": 2024, "lo": 120000, "hi": 700000},
        "maint": 5,
        "first_my": 2020,
        "pin_plot": True,
        "min_comps": 2,       # BaT has few of these (5 coupe, 2 Spyder sold by Dec 2026)
        "year_min_n": 1,      # so a year with one sale still plots
        # Hassan, Dec 15: clean titles only. Read from each sale's Listing Details.
        "page_exclude": [r"\b(salvage|rebuilt|reconstructed|branded|flood|junk|lemon)\b[^|]{0,25}\btitle",
                         r"\btitle\b[^|]{0,30}\b(salvage|rebuilt|reconstructed|branded|flood)",
                         r"\bTMU\b", r"not actual mileage"],
        "note": ("Few BaT sales so far: rear-drive EVOs rarely come up and many end unsold, so the trend and projection are a rough guide. Model launched MY2020."),
    },
    "Lamborghini Huracan EVO RWD Spyder": {
        "url": "https://bringatrailer.com/lamborghini/huaracan/",
        "color": "#7B61FF",
        "blurb": "2020-24 Huracan EVO RWD Spyder - the soft-top rear-drive V10, seven-speed DCT.",
        "spec": {"include": ["evo", "rwd", "spyder"],
                 "exclude": ["trofeo", "replica", "kit car"],
                 "year_min": 2020, "year_max": 2024, "lo": 120000, "hi": 700000},
        "maint": 5,
        "first_my": 2020,
        "pin_plot": True,
        "min_comps": 2,       # BaT has few of these (5 coupe, 2 Spyder sold by Dec 2026)
        "year_min_n": 1,      # so a year with one sale still plots
        # Hassan, Dec 15: clean titles only. Read from each sale's Listing Details.
        "page_exclude": [r"\b(salvage|rebuilt|reconstructed|branded|flood|junk|lemon)\b[^|]{0,25}\btitle",
                         r"\btitle\b[^|]{0,30}\b(salvage|rebuilt|reconstructed|branded|flood)",
                         r"\bTMU\b", r"not actual mileage"],
        "note": ("Few BaT sales so far: rear-drive EVOs rarely come up and many end unsold, so the trend and projection are a rough guide. Model launched MY2020."),
    },
}


# Not full BaT cars (no hist, returns or CSV column from here), but valued from
# their recent sales. 2026-10-30: the 458's Cars.com scrape had stopped reading
# Cars.com at all, and asking x factor read about 20% under recent BaT sales.
VALUE_ONLY_CARS = {
    "Ferrari 458 Italia": {
        "value_min_miles": 30000,
        "url": "https://bringatrailer.com/ferrari/458/",
        "spec": {"include": ["458"], "exclude": ["spider", "speciale", "aperta", "replica", "kit car", "challenge"],
                 "year_min": 2010, "year_max": 2015, "lo": 120000, "hi": 1500000},
    },
    "Ferrari 812 Superfast": {
        "url": "https://bringatrailer.com/ferrari/812-superfast/",
        "spec": {"include": ["superfast"], "exclude": ["gts", "competizione", "replica"],
                 "year_min": 2017, "year_max": 2024, "lo": 200000, "hi": 1500000},
    },
    "Ferrari 812 GTS": {
        "url": "https://bringatrailer.com/ferrari/812-superfast/",
        "spec": {"include": ["gts"], "exclude": ["competizione", "replica"],
                 "year_min": 2020, "year_max": 2024, "lo": 200000, "hi": 2500000},
    },
    "Ferrari F12 Berlinetta": {
        "url": "https://bringatrailer.com/ferrari/f12-berlinetta/",
        "spec": {"include": ["f12"], "exclude": ["tdf", "tour de france", "spider", "trs", "replica"],
                 "year_min": 2013, "year_max": 2017, "lo": 150000, "hi": 1500000},
    },
}


# Production figures, scoped to the SAME spec as each car's filter - the 360 is
# the gated-manual car, so its figures are gated-manual counts, not all 360s.
#
# Each car carries a worldwide figure and/or a North American one, plus its last
# model year. The page picks between them on the US 25-year import rule: once
# every model year is 25+ years old any example can be brought in, so the
# worldwide pool is the relevant one; before that only cars built for North
# America can be registered here, so the N. American count is. The switch
# happens by itself in last_my + 25. Where the preferred figure does not exist
# the page falls back to the other and says so. A leading "~" marks unofficial
# counts (chassis registers, VIN or dealer-data compilations). Applied to EVERY
# car in data.json. Absent: the Emira (in production, no audited total).
PRODUCTION = {
    "Ford GT (2005-2006)": {
        "last_my": 2006,
        "world": {
            "label": "4,038 built",
            "detail": "Every first-generation Ford GT, from the 2004 pre-production cars to the end of the line on 21 September 2006: roughly 550 in 2004, nearly 1,900 in 2005 and just over 1,600 in 2006. Ford had planned 4,500.",
            "src": "Wikipedia - Ford GT",
            "url": "https://en.wikipedia.org/wiki/Ford_GT"
        },
        "na": {
            "label": "~3,900 for N. America",
            "detail": "4,038 built less the roughly 129 European deliveries (101 to the mainland, 28 to the UK). Those are allocation figures rather than audited builds, hence the tilde; about 200 of the North American cars went to Canada.",
            "src": "Wikipedia - Ford GT",
            "url": "https://en.wikipedia.org/wiki/Ford_GT"
        }
    },
    "Porsche Carrera GT": {
        "last_my": 2006,
        "world": {
            "label": "1,270 built",
            "detail": "Every Carrera GT, 2004 to the end of production on 6 May 2006. Porsche had planned 1,500 and stopped early over changing US airbag rules.",
            "src": "Wikipedia - Porsche Carrera GT",
            "url": "https://en.wikipedia.org/wiki/Porsche_Carrera_GT"
        },
        "na": {
            "label": "675 sold new in N. America",
            "detail": "644 United States + 31 Canada, of 1,270 built. The last model year turns 25 in 2031, so until then these are the cars that can legally be registered here.",
            "src": "Wikipedia - Porsche Carrera GT",
            "url": "https://en.wikipedia.org/wiki/Porsche_Carrera_GT"
        }
    },
    "Ferrari 328 GTS/GTB": {
        "last_my": 1989,
        "world": {
            "label": "7,412 built",
            "detail": "6,068 GTS + 1,344 GTB, 1985-1989. One chassis register puts the GTS lower (3,067-4,979); 6,068 is the figure 308-328.com and most references use.",
            "src": "Wikipedia - Ferrari 328",
            "url": "https://en.wikipedia.org/wiki/Ferrari_328"
        },
        "na": None
    },
    "Ferrari Dino 246 GT/GTS": {
        "last_my": 1974,
        "world": {
            "label": "3,761 built",
            "detail": "2,487 GT (357 L + 506 M + 1,624 E series) + 1,274 GTS, 1969-1974. The f-register chassis list and Bonhams catalogue notes agree on 1,624 E-series GTs; the 3,569 on Wikipedia counts only 1,431.",
            "src": "f-register.com; Bonhams",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        },
        "na": None
    },
    "Ferrari 550 Maranello": {
        "last_my": 2001,
        "world": {
            "label": "3,083 built",
            "detail": "550 Maranello coupes, 1996-2001. The 448 Barchettas are counted separately and excluded here, as in the price data. A chassis register counts 3,735 including 33 WSR editions; RM Sotheby's catalogues use roughly 3,000-3,083.",
            "src": "Wikipedia - Ferrari 550",
            "url": "https://en.wikipedia.org/wiki/Ferrari_550"
        },
        "na": None
    },
    "Alfa Romeo GTV 1750/2000": {
        "last_my": 1976,
        "world": {
            "label": "81,728 built",
            "detail": "44,269 1750 GTV (1967-72) + 37,459 2000 GTV (1971-76), all markets.",
            "src": "Wikipedia, citing carsfromitaly.net",
            "url": "https://en.wikipedia.org/wiki/Alfa_Romeo_105/115_Series_Coup%C3%A9s"
        },
        "na": None
    },
    "Porsche Singer 911": {
        "last_my": 1994,
        "world": {
            "label": "300+ built, ongoing",
            "detail": "Singer completed its 300th reimagined 911 in February 2024 and is still building. No later total has been published. Every Singer is built on a 1989-94 964 and titled by that year, so all are past the 25-year line.",
            "src": "Singer Vehicle Design",
            "url": "https://singervehicledesign.com/press/singer-celebrates-300th-restoration-in-california/"
        },
        "na": None
    },
    "Acura NSX (NA2 manual)": {
        "last_my": 2001,
        "world": None,
        "na": {
            "label": "1,173 US manuals",
            "detail": "US-market NA2 six-speeds, 1997-2001 (309 / 230 / 215 incl. 51 Zanardi / 263 / 156 by year); 81 automatics on top, 1,254 in all. No worldwide NA2 or manual split is published - Honda's only worldwide figure is 18,734 NSXs of every kind, 1990-2005.",
            "src": "Ben Lin's US production data (NSX Prime chart)",
            "url": "https://www.nsxprime.com/threads/revised-nsx-production-charts-na1-91-96-na2-97-01-facelift-02-05.218479/"
        }
    },
    "Ferrari 360 (gated manual)": {
        "last_my": 2005,
        "world": None,
        "na": {
            "label": "1,139 US manuals",
            "detail": "US-market gated six-speeds: 469 Modena + 670 Spider, out of 4,199 US cars and 16,365 worldwide (Challenge Stradale excluded). No worldwide manual count is published. The f-register chassis list counts 2,115 manual Spiders worldwide (of 7,565) but has no manual split for coupes.",
            "src": "Sports Car Market, Mar 2013 (via Wikipedia)",
            "url": "https://en.wikipedia.org/wiki/Ferrari_360"
        }
    },
    "Lotus Evora GT (2020-21)": {
        "last_my": 2021,
        "world": None,
        "na": {
            "label": "722 to the US",
            "detail": "374 MY2020 + 348 MY2021 US cars, 535 of them manual. Owner-reported from Lotus Certificates of Provenance, not an official Lotus release. The Evora GT name was North America only, so this is effectively its whole production.",
            "src": "LotusTalk owner thread",
            "url": "https://www.lotustalk.com/threads/my-certificate-of-provenance-arrives-and-2021-evora-total-build-counts.486380/"
        }
    },
    "Audi R8 gen1 V10 (gated)": {
        "last_my": 2015,
        "world": None,
        "na": {
            "label": "~743 to the US",
            "detail": "US gated six-speed V10 coupes: 717 V10 (12 MY09, 208 MY10, 199 MY11, 212 MY12, 51 MY14, 35 MY15) + 26 V10 plus. Compiled from Audi of America data by R. N. Labas, who notes about 10 cars may sit in the wrong year. No worldwide manual count exists; Audi built just over 26,000 first-gen R8s of every kind.",
            "src": "R. N. Labas R8 V10 register (Audi of America data)",
            "url": "https://www.r8talk.com/threads/production-numbers-for-us-manual-transmission-v8s-v10s.129153/"
        }
    },
    "Porsche 997.2 Turbo S": {
        "last_my": 2013,
        "world": {
            "label": "3,095 coupes",
            "detail": "997.2 Turbo S coupes, MY2011-2013, worldwide. No North American coupe split survives: PCNA data put the North American total at 2,333 Turbo S of both bodies, and 222 of the MY2013 coupes. There was no 997.1 Turbo S; the '2,000' sometimes quoted was a launch-era figure the factory-archive count does not support.",
            "src": "Marc Bongers, Porsche Serienfahrzeuge (ex-Porsche archive); Streather",
            "url": "https://rennlist.com/forums/997-turbo-forum/848248-so-when-do-the-997-turbo-s-begin-to-appreciate-2.html"
        },
        "na": None
    },
    "Ferrari 458 Italia": {
        "last_my": 2015,
        "world": {
            "label": "~11,856 built",
            "detail": "458 Italia coupes, 2009-2015; Spider and Speciale are separate. An earlier count by the same register, quoted by Forza, was 9,944. Ferrari does not publish model totals; this is a count of chassis numbers. Ferrari North America has never published US numbers by model, and NHTSA recall filings give only multi-model totals.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        },
        "na": None
    },
    "Ferrari 458 Spider": {
        "last_my": 2015,
        "world": {
            "label": "~6,000 est.",
            "detail": "Estimate only, 458 Spider, 2011-2015; the Speciale A (499 official) is separate. Ferrari never published a Spider total and the f-register list gives no Spider count, so this is not a chassis count. ConceptCarz lists 6,000; Ferrari of Fort Lauderdale's blog gives about 6,248 as a market estimate, though its Italia figure also runs above f-register's count. Ferrari North America has never published US numbers by model.",
            "src": "ConceptCarz; Ferrari of Fort Lauderdale",
            "url": "https://www.ferrarifl.com/blog/ferrari-458-italia/"
        },
        "na": None
    },
    "Ferrari F12 Berlinetta": {
        "last_my": 2017,
        "world": {
            "label": "~4,802 built",
            "detail": "F12berlinetta, 2012-2017; the 799 F12tdf are separate. Ferrari does not publish model totals; this is a count of chassis numbers. Ferrari North America has never published US numbers by model, and NHTSA recall filings give only multi-model totals.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        },
        "na": None
    },
    "Ferrari 812 Superfast": {
        "last_my": 2023,
        "world": {
            "label": "~5,124 built",
            "detail": "812 Superfast, 2017-2023; the Competizione (999 official) and Competizione A (599 official) are separate. Ferrari does not publish model totals; this is a count of chassis numbers. Ferrari North America has never published US numbers by model, and NHTSA recall filings give only multi-model totals.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        },
        "na": None
    },
    "Ferrari 812 GTS": {
        "last_my": 2023,
        "world": {
            "label": "~5,348 built",
            "detail": "812 GTS, 2019-2022. Ferrari does not publish model totals; this is a count of chassis numbers. Ferrari North America has never published US numbers by model, and NHTSA recall filings give only multi-model totals.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        },
        "na": None
    },
    "Ferrari F355 Berlinetta (gated manual)": {
        "last_my": 1999,
        "na": None,
        "world": {
            "label": "~3,822 built",
            "detail": "Gated-manual F355 Berlinettas, 1994-1999, worldwide: 3,931 manual chassis in the register less the 109 Challenge conversions. Another 1,049 were F1. Totals reconcile within ~2% of the 4,871 Berlinettas usually quoted.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        }
    },
    "Ferrari F355 GTS (gated manual)": {
        "last_my": 1999,
        "na": None,
        "world": {
            "label": "~2,003 built",
            "detail": "Gated-manual F355 GTS targas, 1994-1998, worldwide; another 526 were F1. Totals reconcile within ~2% of the 2,577 GTS usually quoted.",
            "src": "f-register.com production list (Matthias Urban)",
            "url": "https://f-register.com/About-the-Cars/Production-Numbers"
        }
    },
    "Dodge Viper GTS/GT (Gen 5)": {
        "last_my": 2017,
        "na": {
            "label": "1,405 GTS to N. Am.",
            "detail": "Gen 5 GTS coupes for the US and Canada, 2013-2017: 745 / 572 / 37 / 16 / 34 by year (1,224 US + 181 Canada). The GT is not counted separately - the registry folds it into 'SRT Coupe' with the base car. Wikipedia's 2,427 total for the whole generation disagrees with the registry's VIN-verified build table (~3,900), which is used here.",
            "src": "International Viper Registry (Viper Club of America), VIN-verified",
            "url": "https://www.theviperregistry.com/build.php"
        },
        "world": {
            "label": "1,529 GTS built",
            "detail": "Gen 5 GTS coupes worldwide, 2013-2017: 782 / 627 / 66 / 18 / 36 by year, 124 of them exported outside North America. GT not counted separately.",
            "src": "International Viper Registry (Viper Club of America), VIN-verified",
            "url": "https://www.theviperregistry.com/build.php"
        }
    },
    # Lamborghini publishes no gearbox or market split, so both figures are
    # all-gearbox worldwide counts; the page says so rather than inventing an
    # e-gear or US number. Wikipedia's per-year roadster table (80/234/121 then
    # 206/183/57/18) and duPont Registry's Volkswagen-sourced 435 / 464 agree.
    "Lamborghini Murcielago Roadster 6.2 (e-gear)": {
        "last_my": 2006,
        "world": {
            "label": "435 roadsters built",
            "detail": "All 2004-06 Murcielago Roadsters, every gearbox: 80 / 234 / 121 by year. No e-gear or US split is published; e-gear was the large majority. Some 2006 builds may be early LP640s.",
            "src": "Wikipedia production table; duPont Registry (Volkswagen annual figures)",
            "url": "https://en.wikipedia.org/wiki/Lamborghini_Murci%C3%A9lago"
        }
    },
    "Lamborghini Murcielago LP640 Roadster (e-gear)": {
        "last_my": 2010,
        "world": {
            "label": "~414 roadsters built",
            "detail": "464 roadsters built 2007-10 (206 / 183 / 57 / 18) less the 50 LP650-4s, every gearbox. Factory six-speed LP640 roadsters are a handful - about 8 for the US.",
            "src": "Wikipedia production table; duPont Registry (Volkswagen annual figures)",
            "url": "https://en.wikipedia.org/wiki/Lamborghini_Murci%C3%A9lago"
        }
    },
    "Lamborghini Murcielago 6.2 Coupe (6-speed)": {
        "last_my": 2006,
        "world": {
            "label": "1,788 coupes built",
            "detail": "All 2001-06 Murcielago coupes, every gearbox: 65 / 442 / 424 / 304 / 230 / 323 by year, including the 50 40th Anniversary cars. No gearbox or US split is published.",
            "src": "Wikipedia - Lamborghini Murcielago (production table)",
            "url": "https://en.wikipedia.org/wiki/Lamborghini_Murci%C3%A9lago"
        }
    },
    "Lamborghini Murcielago 6.2 Coupe (e-gear)": {
        "last_my": 2006,
        "world": {
            "label": "1,788 coupes built",
            "detail": "All 2001-06 Murcielago coupes, every gearbox: 65 / 442 / 424 / 304 / 230 / 323 by year, including the 50 40th Anniversary cars. No gearbox or US split is published.",
            "src": "Wikipedia - Lamborghini Murcielago (production table)",
            "url": "https://en.wikipedia.org/wiki/Lamborghini_Murci%C3%A9lago"
        }
    },
    "Lamborghini Murcielago LP640 Coupe (e-gear)": {
        "last_my": 2010,
        "world": {
            "label": "1,296 coupes built 2007-10",
            "detail": "All 2007-10 coupes (423 / 454 / 274 / 145), every gearbox - this INCLUDES the LP670-4 SuperVeloce, whose own count is disputed (186 commonly cited, a registry tracks 268), so no LP640-only figure is given.",
            "src": "Wikipedia - Lamborghini Murcielago (production table)",
            "url": "https://en.wikipedia.org/wiki/Lamborghini_Murci%C3%A9lago"
        }
    }
}

# CPI-U annual averages, needed because the BaT windows reach back further than
# the dashboard's own 2020-2026 `years` axis. Without this the 10-yr figures
# cannot be inflation-adjusted at all.
CPI_BY_YEAR = {2014: 236.7, 2015: 237.0, 2016: 240.0, 2017: 245.1, 2018: 251.1,
               2019: 255.7, 2020: 257.8, 2021: 271.7, 2022: 296.3, 2023: 305.1,
               2024: 314.2, 2025: 323.6, 2026: 337.2}


def odometer(s, cache, budget):
    """Listing-page odometer for one sale, from the cache or one page fetch.

    A failed fetch is not cached, so it is retried next run; past the per-run
    budget the sale is treated as unknown mileage for this run only."""
    url = s["url"]
    if url in cache:
        return cache[url]
    if budget["left"] <= 0:
        return None
    budget["left"] -= 1
    try:
        cache[url] = listing_odometer(url)
    except Exception:
        time.sleep(20)                      # usually a 429; back off and move on
        return None
    time.sleep(1.0)
    return cache[url]


def page_flags(s, cache, flags, budget, patterns):
    """page_exclude patterns matched by one sale's Listing Details, from the
    flags cache or one page fetch (which also fills the odometer cache, so the
    page is read once). None = page not read this run."""
    url = s["url"]
    if url in flags:
        return flags[url]
    if budget["left"] <= 0:
        return None
    budget["left"] -= 1
    try:
        lines = listing_details(url)
    except Exception:
        time.sleep(20)                      # usually a 429; back off and move on
        return None
    text = " | ".join(lines)
    flags[url] = [p for p in patterns if re.search(p, text, re.I)]
    cache.setdefault(url, odometer_from_details(lines))
    time.sleep(1.0)
    return flags[url]


def collect(cfg, cache, budget, flags=None):
    """Sold comps for one car, honouring any_of by merging passes on URL, plus
    the driven subset (DRIVEN_BAND on the listing-page odometer)."""
    if cfg.get("url_candidates"):
        # Where BaT's model-page slug is not known for sure (the Huracan EVO
        # RWD, 2026-12-15: /lamborghini/huracan/ returned an HTTP error), every
        # candidate page is read and their sales merged on listing URL; pages
        # that fail are skipped. cfg["url"] becomes the first page that worked,
        # for the page's BaT link. Fails only if none of them can be read.
        # 2026-12-15: none of the guessed slugs opened either, so the make page
        # (e.g. /lamborghini/) is also read for every model link matching
        # `discover`, and those pages are tried too.
        cands = list(cfg["url_candidates"])
        disc = cfg.get("discover")
        if disc:
            try:
                html = bat_get(disc["make_url"])
                make = disc["make_url"].rstrip("/").rsplit("/", 1)[-1]
                # BaT often embeds its links in JSON with escaped slashes (\/).
                slugs = sorted(set(re.findall(r"\\?/" + make + r"\\?/([A-Za-z0-9%-]+)\\?/", html)))
                cfg["make_slugs"] = slugs
                # Where the model is named on the page, keep a little context
                # around it so a failed run still shows how BaT links it.
                ctx = [html[max(0, m.start() - 60):m.end() + 40]
                       for m in re.finditer(disc["slug_re"], html)][:3]
                cfg["make_ctx"] = " || ".join(re.sub(r"\s+", " ", c) for c in ctx)
                for slug in slugs:
                    if not re.search(disc["slug_re"], slug):
                        continue
                    u = disc["make_url"].rstrip("/") + "/" + slug + "/"
                    if u not in cands:
                        cands.append(u)
            except Exception as e:
                cfg["discover_error"] = f"{type(e).__name__}: {e}"[:120]
        items, seen, ok, errs = [], set(), [], []
        for u in cands:
            try:
                got, _ = fetch_all_completed(u)
            except Exception as e:
                errs.append(f"{u.rstrip('/').rsplit('/', 1)[-1]}={type(e).__name__}:{str(e)[:40]}")
                continue
            ok.append(u)
            for it in got:
                if it.get("url") not in seen:
                    seen.add(it.get("url"))
                    items.append(it)
        if not ok:
            raise RuntimeError("no BaT model page could be read: " + "; ".join(errs)
                               + (f"; make page {cfg['discover_error']}" if cfg.get("discover_error") else "")
                               + f"; make-page model slugs: {','.join(cfg.get('make_slugs') or []) or 'none'}"
                               + f"; context: {cfg.get('make_ctx') or 'none'}")
        cfg["url"] = ok[0]
        cfg["urls_ok"] = ok
    else:
        items, _ = fetch_all_completed(cfg["url"])
    alts = cfg.get("any_of") or [None]
    merged = {}
    for alt in alts:
        spec = dict(cfg["spec"])
        if alt:
            spec["include"] = list(spec.get("include", [])) + [alt]
        for s in parse_sold(items, spec):
            merged[s["url"]] = s
    all_sold = sorted(merged.values(), key=lambda s: s["ts"])
    if cfg.get("page_exclude"):
        flags = {} if flags is None else flags
        all_sold = [s for s in all_sold
                    if page_flags(s, cache, flags, budget, cfg["page_exclude"]) == []]

    lo, hi = DRIVEN_BAND
    driven = []
    for s in all_sold:
        s["odo"] = odometer(s, cache, budget)
        if s["odo"] is not None and lo <= s["odo"] <= hi:
            driven.append(s)
    return all_sold, driven


def annual_detail(sold, min_n=2):
    """Per-year median, sample size and interquartile band, in $000s.

    `annual_medians` gives only year/median/n. The band and the per-year n are
    what let a consumer see that a window's ENDPOINT rests on a thin sample --
    the 997.2's 2026 median moved 34 points on a single extra sale -- so both
    are published rather than recomputed downstream.
    """
    by = {}
    for s in sold:
        by.setdefault(s["date"][:4], []).append(s["price"])
    out = []
    for y, v in sorted(by.items()):
        if len(v) < min_n:
            continue
        v = sorted(v)
        q = lambda f: v[min(len(v) - 1, max(0, int(round(f * (len(v) - 1)))))]
        out.append({"year": int(y), "median": round(statistics.median(v) / 1000.0, 1),
                    "n": len(v), "lo": round(q(0.25) / 1000.0, 1), "hi": round(q(0.75) / 1000.0, 1)})
    return out


# The headline value is the median of the latest sales, not the calendar year's:
# the market moves too fast for a year-to-date median. Backtested 2026-10-30 by
# predicting each sale from the ones before it. Typical miss, 458s since 2023:
# year-to-date 15.7%, 180 days 14.7%, this rule 13.5%. All 20 cars: 19.6%, 18.9%,
# 18.9%. One sale alone missed by 18.9%, so three is the floor. A rare car with
# fewer than three sales in the window widens to its latest three, however old.
RECENT_MAX = 7
RECENT_MIN = 3
RECENT_DAYS = 90


def recent_value(sold, now=None):
    """Median of the latest sales ($000s) plus how many and over what dates."""
    if len(sold) < RECENT_MIN:
        return None
    now = now if now is not None else datetime.now(timezone.utc).timestamp()
    pool = [s for s in sold[-RECENT_MAX:] if now - s["ts"] <= RECENT_DAYS * 86400]
    if len(pool) < RECENT_MIN:
        pool = sold[-RECENT_MIN:]
    return {"value": round(statistics.median(s["price"] for s in pool) / 1000.0, 1),
            "n": len(pool), "from": pool[0]["date"], "to": pool[-1]["date"]}


def recent_comps(sold, cfg):
    """Sales the headline value may use: cars with a value_min_miles floor count
    only sales with a known odometer at or above it. History and returns keep
    every sale, so a floored car's current point sits on a different pool."""
    floor = cfg.get("value_min_miles")
    return [s for s in sold if (s.get("odo") or 0) >= floor] if floor else sold


def floored_value(sold, cfg):
    """recent_value() on the value_min_miles pool. A car with `mileage_adj` whose
    floored pool is too thin (the Z06: almost every one sells with under 5k
    miles) widens to its latest all-mileage sales times that factor, and says so
    in the result's `basis` so the page can show it."""
    rec = recent_value(recent_comps(sold, cfg))
    if rec:
        rec["min_miles"] = cfg.get("value_min_miles")
        return rec
    adj = cfg.get("mileage_adj")
    if not adj or not cfg.get("value_min_miles"):
        return None
    rec = recent_value(sold)
    if not rec:
        return None
    n_floor = len(recent_comps(sold, cfg))
    rec["raw"] = rec["value"]
    rec["value"] = round(rec["value"] * adj, 1)
    rec["min_miles"] = None
    rec["adj"] = adj
    rec["basis"] = (f"only {n_floor} BaT sale{'s' if n_floor != 1 else ''} at "
                    f"{cfg['value_min_miles'] // 1000}k+ mi, so the latest {rec['n']} all-mileage "
                    f"sales (${rec['raw']:.0f}k) x {adj} mileage adjustment")
    return rec


YEAR_S = 365.2425 * 86400
# Look-back for the live backtest that gates the estimator (years of sales scored).
BACKTEST_YEARS = 3
# Sales the gate must have scored before its verdict counts; below this (a run
# where most scrapes failed) the previous run's decision stands.
BACKTEST_MIN_N = 200
# Mileage the "driven" value is quoted at: the middle of DRIVEN_BAND.
DRIVEN_MILES = 40000


def est_block(sold, cfg, now):
    """valuation.estimate() for one car at its reference mileage, in the page's
    units ($000s). None when the car is too thin or states no mileages."""
    floor = cfg.get("value_min_miles")
    ref = valuation.ref_miles(sold, floor)
    e = valuation.estimate(sold, now, ref) if ref is not None else None
    if not e:
        return None
    k = lambda v: round(v / 1000.0, 1)
    odos = sorted(s["odo"] for s in sold if s.get("odo") is not None)
    if not odos:
        return None
    q = lambda f: odos[int(round(f * (len(odos) - 1)))]
    old = valuation.old_rule(recent_comps(sold, cfg), now)
    # Sales "behind" the figure, for the n the page and the asset tracker show:
    # the last 12 months' worth, or the effective sample if that is larger.
    n = max(sum(1 for s in sold if now - s["ts"] <= YEAR_S), min(len(sold), int(round(e["n_eff"]))), 1)
    used = sold[-n:]
    return {
        "value": k(e["value"]), "lo": k(e["lo"]), "hi": k(e["hi"]),
        "sale_lo": k(e["sale_lo"]), "sale_hi": k(e["sale_hi"]),
        "miles": ref, "gamma": round(e["gamma"], 3),
        "n": n, "from": used[0]["date"], "to": used[-1]["date"],
        "n_eff": round(e["n_eff"], 1), "newest_days": int(e["newest_days"]),
        "half_life": int(round(e["half_life"])),
        "spread_pct": round((math.exp(e["sigma"]) - 1) * 100, 1),
        "odo_lo": q(0.05), "odo_hi": q(0.95),
        "median_rule": k(old) if old else None,
    }


def apply_valuation(d, sales, now, log):
    """Publish each car's mileage-standardised estimate (`est`) and, if the live
    backtest says it beats the old latest-sales median, make it the headline.

    `sales` maps car name -> (sold comps, cfg) for every car scraped this run.
    The gate is re-run on every refresh over the last BACKTEST_YEARS of sales,
    predicting each sale only from the ones before it: the estimator must miss
    individual sales by less (given their mileage) AND be no worse blind, at
    the reference mileage, which is the headline's own job. If it ever stops
    winning, the page falls back to the old rule by itself and says so."""
    prev = d.get("valuation") or {}
    bt = valuation.backtest({n: s for n, (s, _) in sales.items()}, now - BACKTEST_YEARS * YEAR_S)
    if bt and bt["n"] >= BACKTEST_MIN_N:
        adopted = (bt["new_median_pct"] < bt["old_median_pct"]
                   and bt["blind_mean_pct"] < bt["old_mean_pct"])
        verdict = bt
    else:                                   # too little scraped this run to judge
        adopted = bool(prev.get("adopted"))
        verdict = prev.get("backtest")
    d["valuation"] = {
        "method": "mileage-standardised, time-weighted median of BaT sold comps",
        "adopted": adopted, "backtest": verdict, "backtest_years": BACKTEST_YEARS,
        "offset": valuation.OFFSET, "half_life": valuation.HALF_LIFE,
        "updated": datetime.fromtimestamp(now, timezone.utc).strftime("%Y-%m-%d"),
    }
    if verdict:
        log.append(f"valuation: {'ADOPTED' if adopted else 'shadow only'} - typical miss "
                   f"{verdict['new_median_pct']}% vs {verdict['old_median_pct']}% old rule "
                   f"(blind {verdict['blind_median_pct']}%), n={verdict['n']}")
    for name, (sold, cfg) in sales.items():
        car = d["cars"].get(name)
        if not car:
            continue
        # The Z06 is valued off a mileage it has no sales at (x mileage_adj, then
        # blended with asks); extrapolating this estimator out to 30k miles from
        # comps that stop at 14k would be a guess, so it keeps its own path.
        blk = None if cfg.get("mileage_adj") else est_block(sold, cfg, now)
        if not blk:
            car.pop("est", None)
            continue
        car["est"] = blk
        if not adopted:
            continue
        v = blk["value"]
        car["hist"][-1] = v
        car["recent"] = {"value": v, "n": blk["n"], "from": blk["from"], "to": blk["to"],
                         "min_miles": cfg.get("value_min_miles"), "method": "est",
                         "miles": blk["miles"], "lo": blk["lo"], "hi": blk["hi"],
                         "median_rule": blk["median_rule"]}
        dv = car.get("driven")
        if dv and blk["odo_lo"] <= DRIVEN_MILES <= blk["odo_hi"]:
            e = valuation.estimate(sold, now, DRIVEN_MILES)
            if e:
                dv["latest_median"] = dv["latest"]
                dv["latest"] = round(e["value"] / 1000.0, 1)
                dv["est_miles"] = DRIVEN_MILES


def write_sales(d, sales, now, log):
    """sales.json: each car's individual sales and its mileage lines, computed by
    the same valuation.py as the headline value, so the graph and the table agree.
    A car whose scrape failed this run keeps its last good entry."""
    try:
        with open(SALES_JSON) as f:
            old = json.load(f)["cars"]
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    cars, fresh = {}, 0
    for name in d["cars"]:
        if name in sales:
            sold = sorted(sales[name][0], key=lambda s: s["ts"])
            cars[name] = {
                "now": int(now),
                "sales": [[int(s["ts"] // 86400), round(s["price"]), s.get("odo"), s["title"],
                           s["url"].replace("https://bringatrailer.com/", "")] for s in sold],
                "curve": valuation.mileage_curves(sold, now, step=14)}
            fresh += 1
        elif name in old:
            cars[name] = old[name]
    if not cars:
        raise ValueError("no sales to publish")
    tmp = SALES_JSON + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"updated": d["updated"], "cars": cars}, f, separators=(",", ":"), allow_nan=False)
    os.replace(tmp, SALES_JSON)
    log.append(f"sales.json: {sum(len(c['sales']) for c in cars.values())} sales, {len(cars)} cars, "
               f"{fresh} fresh, {sum(bool(c['curve']['ok']) for c in cars.values())} with mileage lines")


def rebase_proj(car, n):
    """Base-case projection compounding from today's value at the car's own
    base rate. The four value-only cars kept a hand-entered path whose first
    point alone was overwritten each run, so the base case read e.g. F12 $464k
    (2026) -> $402k (2027) against a stated +3.5%/yr."""
    r = (car.get("cagr") or {}).get("base")
    v0 = car["hist"][-1]
    if r is not None and v0 is not None:
        car["proj"] = [round(v0 * (1 + r) ** i, 1) for i in range(n)]


def ask_mile_factor(miles, adj):
    """Scale one ask to the 30k-mile basis: `adj` at 2k miles or less (or
    unknown - nearly every Z06 for sale is low-mileage), rising linearly to 1.0
    at 30k. Higher-mileage asks are left as they are."""
    if miles is None:
        return adj
    t = max(0.0, min(1.0, (30000 - miles) / 28000.0))
    return 1 - (1 - adj) * t


def ask_blend(cfg, car, bat_value, log, name):
    """Blend the BaT-derived value with the asking evidence, half and half.
    Returns (blend dict or None, forum block). The forum scrape keeps its
    last-good copy on any failure, like every other source."""
    forum = car.get("forum")
    if cfg.get("forum"):
        try:
            asks = forum_asks.fetch_asks()
            forum = {"src": "CorvetteForum", "url": forum_asks.BASE,
                     "updated": datetime.now(timezone.utc).strftime("%Y-%m-%d"),
                     "n": len(asks),
                     "median": round(statistics.median(a["price"] for a in asks), 1) if asks else None,
                     "asks": asks}
            log.append(f"{name}: CorvetteForum {len(asks)} asks")
        except Exception as e:
            log.append(f"{name}: CorvetteForum FAILED ({type(e).__name__}) - kept last-good")
    adj, hc = cfg.get("mileage_adj", 1.0), cfg["ask_haircut"]
    pts = [(p, mi, "Cars.com") for p, mi in (car.get("asking_pts") or [])]
    pts += [(a["price"], a.get("miles"), "CorvetteForum") for a in ((forum or {}).get("asks") or [])]
    if len(pts) < 3 or bat_value is None:
        return None, forum
    norm = [p * ask_mile_factor(mi, adj) for p, mi, _ in pts]
    ask_v = round(statistics.median(norm) * hc, 1)
    n_cc = sum(1 for x in pts if x[2] == "Cars.com")
    return {"value": round((bat_value + ask_v) / 2, 1), "bat": bat_value, "ask": ask_v,
            "ask_median_30k": round(statistics.median(norm), 1), "haircut": hc,
            "n_cars_com": n_cc, "n_forum": len(pts) - n_cc, "weights": {"bat": 0.5, "ask": 0.5}}, forum


def scale_windows(wins, adj):
    """Window dicts with their $ levels (from / to) on the mileage basis;
    percentages are ratios, so unchanged."""
    out = {}
    for k, w in wins.items():
        w = dict(w)
        for f in ("from", "to", "adj_from"):
            if w.get(f) is not None:
                w[f] = round(w[f] * adj, 1)
        out[k] = w
    return out


def to_hist(series, years, first_my=None):
    """Annual medians -> one value per dashboard year, in $000s.

    Missing years are linearly interpolated; years outside the observed range
    carry the nearest observation. Years before `first_my` (a car that did not
    exist yet) are None rather than a copy of its first median. Returns None if
    there is nothing to work with.
    """
    if not series:
        return None
    by = {p["year"]: p["median"] / 1000.0 for p in series}
    known = sorted(by)
    out = []
    for y in years:
        if first_my and y < first_my:
            out.append(None)
            continue
        if y in by:
            out.append(round(by[y], 1))
            continue
        lo = [k for k in known if k < y]
        hi = [k for k in known if k > y]
        if lo and hi:
            a, b = lo[-1], hi[0]
            t = (y - a) / (b - a)
            out.append(round(by[a] + (by[b] - by[a]) * t, 1))
        else:
            out.append(round(by[known[0] if not lo else known[-1]], 1))
    return out


# Share of a look-back that a window's actual span (between the two pools'
# average sale dates) must cover before it is published at all.
MIN_SPAN_SHARE = 0.6

# Look-backs (years) published for the return chart's duration slider.
LOOKBACKS = tuple(range(1, 11))

# Sales needed at EACH end of a window before the page stops flagging it "thin".
THIN_POOL = 5


def _frac_year(s):
    """Sale date as a fractional year, e.g. mid-2025 -> 2025.5."""
    return 1970 + s["ts"] / (365.2425 * 86400)


def _cpi_at(t):
    """CPI-U at a fractional year. The table holds annual averages, which sit
    at mid-year, so interpolate between mid-years and hold flat past the ends."""
    ys = sorted(CPI_BY_YEAR)
    x = t - 0.5
    if x <= ys[0]:
        return CPI_BY_YEAR[ys[0]]
    if x >= ys[-1]:
        return CPI_BY_YEAR[ys[-1]]
    y0 = int(x)
    f = x - y0
    return CPI_BY_YEAR[y0] + (CPI_BY_YEAR[y0 + 1] - CPI_BY_YEAR[y0]) * f


def _honesty(w, base, top, span, extra):
    """Add to one window dict (a) an 80% interval on its change and (b) the same
    change with every sale first moved to one common mileage.

    (a) The figure is a ratio of two pooled medians, and some pools hold 2-7
    sales. ratio_lo / ratio_hi bound to/from; ci_lo_pct / ci_hi_pct are the
    same bounds as %/yr. An interval that spans zero means the sign of the
    "appreciation" is not established by the sales there are.
    (b) Pooled medians also move when the MIX of cars moves: if the later pool
    holds lower-mileage cars the median rises with no change in what any given
    car is worth. adj_ratio / cagr_adj_pct hold the like-for-like change."""
    if not extra:
        return w
    a = statistics.median(s["price"] for s in base)
    b = statistics.median(s["price"] for s in top)
    hw = valuation.median_ci(len(base), len(top), extra.get("sigma"))
    if hw is not None and a > 0 and span > 0:
        r = b / a
        w["ratio_lo"], w["ratio_hi"] = round(r * math.exp(-hw), 4), round(r * math.exp(hw), 4)
        w["ci_lo_pct"] = round((w["ratio_lo"] ** (1 / span) - 1) * 100, 1)
        w["ci_hi_pct"] = round((w["ratio_hi"] ** (1 / span) - 1) * 100, 1)
        w["ci_level"] = 80
    g, ref = extra.get("gamma"), extra.get("miles")
    if g is not None and ref is not None:
        aa = statistics.median(valuation.adjusted_price(s, g, ref) for s in base)
        bb = statistics.median(valuation.adjusted_price(s, g, ref) for s in top)
        if aa > 0 and span > 0:
            w["adj_ratio"] = round(bb / aa, 4)
            w["cagr_adj_pct"] = round(((bb / aa) ** (1 / span) - 1) * 100, 1)
            w["adj_miles"] = ref
            w["adj_from"] = round(aa / 1000.0, 1)     # what adj_ratio starts from, for the page's upkeep maths
    return w


def window_extra(sold, now):
    """Per-car inputs for _honesty(): raw price dispersion, mileage elasticity
    and the reference mileage. None for a car too thin to measure them."""
    if len(sold) < valuation.MIN_COMPS:
        return None
    return {"sigma": valuation.dispersion(sold), "gamma": valuation.elasticity(sold, now),
            "miles": valuation.ref_miles(sold)}


def windows(sold, wins=(5, 10), extra=None):
    """Total and per-year appreciation over each look-back in `wins` (years),
    from POOLED two-year ends rather than single calendar years.

    Comparing one year's median with another's let 3-5 sales set a car's whole
    5-yr figure: the F355 Berlinetta read +89% off a 2026 median of three cars
    (one a 17k-mile $355k outlier) while its 2021-22 -> 2025-26 pooled median
    was flat. Each end is now the median of a two-calendar-year pool - the latest
    two years, and the two years ~5 (or ~10) before them, moving later if that
    pool is empty, as before. The span is measured between the pools' average
    SALE DATES, so a part-year at the end does not flatter the CAGR, and CPI is
    read at those same dates so the page can deflate exactly. n_from / n_to are
    published so the page can flag a window resting on few sales.

    A 1-yr window cannot use two-year pools (they would overlap), so it compares
    the last 12 months of sales with the 12 months before, by sale date."""
    if not sold:
        return {}
    out = {}
    if 1 in wins:
        tmax = max(_frac_year(s) for s in sold)
        top1 = [s for s in sold if _frac_year(s) > tmax - 1]
        base1 = [s for s in sold if tmax - 2 < _frac_year(s) <= tmax - 1]
        if len(top1) >= 2 and len(base1) >= 2:
            a = statistics.median(s["price"] for s in base1)
            b = statistics.median(s["price"] for s in top1)
            t0 = statistics.mean(_frac_year(s) for s in base1)
            t1 = statistics.mean(_frac_year(s) for s in top1)
            span = t1 - t0
            if span > 0.3:
                out["w1"] = _honesty({
                    "from_year": int(t0), "to_year": int(t1),
                    "from_label": "prior 12 mo", "to_label": "last 12 mo",
                    "from": round(a / 1000.0, 1), "to": round(b / 1000.0, 1),
                    "n_from": len(base1), "n_to": len(top1),
                    "total_pct": round((b / a - 1) * 100, 1),
                    "cagr_pct": cagr(a, b, span), "span_years": round(span, 2),
                    "cpi_from": round(_cpi_at(t0), 1), "cpi_to": round(_cpi_at(t1), 1),
                    "t_from": round(t0, 3), "t_to": round(t1, 3), "pooled": True,
                }, base1, top1, span, extra)
    L = max(int(s["date"][:4]) for s in sold)
    pool = lambda y0, y1: [s for s in sold if y0 <= int(s["date"][:4]) <= y1]
    top = pool(L - 1, L)
    if len(top) < 2:
        return out
    to_med = statistics.median(s["price"] for s in top)
    t1 = statistics.mean(_frac_year(s) for s in top)
    for win in (w for w in wins if w >= 2):
        base = None
        for y0 in range(L - 1 - win, L - 2):      # base pool must end before the top pool starts
            p = pool(y0, y0 + 1)
            if len(p) >= 2:
                base = (y0, p)
                break
        if not base:
            continue
        y0, p = base
        from_med = statistics.median(s["price"] for s in p)
        t0 = statistics.mean(_frac_year(s) for s in p)
        span = t1 - t0                  # rounded only when published, not before annualising
        # A look-back needs most of its length in actual sales. Without this a
        # car whose BaT history starts in 2020 fell back to the same earliest
        # pool for every look-back, so its "10-yr" CAGR was its 5-yr one
        # relabelled (the Carrera GT and the Murcielagos showed identical
        # columns). 60% of N: 3 yrs for the 5-yr column, 6 for the 10-yr.
        if span < max(1, MIN_SPAN_SHARE * win):
            continue
        out[f"w{win}"] = _honesty({
            "from_year": y0, "to_year": L,
            "from_label": f"{y0}-{str(y0 + 1)[2:]}", "to_label": f"{L - 1}-{str(L)[2:]}",
            "from": round(from_med / 1000.0, 1), "to": round(to_med / 1000.0, 1),
            "n_from": len(p), "n_to": len(top),
            "total_pct": round((to_med / from_med - 1) * 100, 1),
            "cagr_pct": cagr(from_med, to_med, span),
            "span_years": round(span, 2),
            "cpi_from": round(_cpi_at(t0), 1), "cpi_to": round(_cpi_at(t1), 1),
            # Average sale dates of each pool - the page measures AAPL / S&P
            # over exactly these dates so the comparison is like for like.
            "t_from": round(t0, 3), "t_to": round(t1, 3),
            "pooled": True,
        }, p, top, span, extra)
    return out

# The Google Sheet pulls this with IMPORTDATA, which re-fetches on its own
# schedule - so the chart there tracks this CI without anyone touching it.
# One row per calendar year, one column per car; values are YEAR-OVER-YEAR
# percent change in the annual median. Blank where a year has too few sales to
# median honestly (annual_medians requires n>=2).
CSV_NAME = "appreciation.csv"
CSV_FIRST = ["Acura NSX (NA2 manual)", "Ferrari 360 (gated manual)",
             "Audi R8 gen1 V10 (gated)", "Porsche 997.2 Turbo S"]


def write_csv(series_by_car):
    ordered = [c for c in CSV_FIRST if series_by_car.get(c)]
    ordered += [c for c in series_by_car if c not in ordered and series_by_car.get(c)]
    years = sorted({p["year"] for c in ordered for p in series_by_car[c]})
    lines = ["Year," + ",".join(ordered)]
    for y in years:
        row = [str(y)]
        for c in ordered:
            pts = {p["year"]: p["median"] for p in series_by_car[c]}
            prev = pts.get(y - 1)
            row.append(f"{(pts[y] / prev - 1) * 100:.1f}" if (y in pts and prev) else "")
        lines.append(",".join(row))
    with open(os.path.join(ROOT, CSV_NAME), "w") as f:
        f.write("\n".join(lines) + "\n")
    return len(years), len(ordered)


def main():
    with open(DATA) as f:
        d = json.load(f)
    years, pyears = d["years"], d["pyears"]
    log = []
    series_by_car = {}
    now = datetime.now(timezone.utc).timestamp()
    sales = {}                # car -> (sold comps, cfg), for the value estimator
    try:
        with open(ODO_CACHE) as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    budget = {"left": ODO_FETCH_CAP}
    try:
        with open(FLAGS_CACHE) as f:
            flags = json.load(f)
    except (OSError, ValueError):
        flags = {}

    for name, cfg in BAT_CARS.items():
        try:
            all_sold, driven = collect(cfg, cache, budget, flags)
        except Exception as e:                      # keep last-good on any failure
            log.append(f"{name}: FAILED ({type(e).__name__})"
                       + (f" {str(e)[:1500]}" if cfg.get("url_candidates") else ""))
            continue
        if len(all_sold) < cfg.get("min_comps", 8):
            log.append(f"{name}: only {len(all_sold)} comps, skipped")
            continue

        # A thin car (year_min_n=1) uses single-sale years, and its line starts
        # at its first sale rather than copying that price back to launch.
        ymn = cfg.get("year_min_n", 2)
        s_all = annual_medians(all_sold, min_n=ymn)
        series_by_car[name] = s_all
        sales[name] = (all_sold, cfg)
        if cfg.get("dashboard") is False:
            # CSV column only: kept so later columns don't shift (the sheet reads
            # them by position). Removed from the dashboard, with a last-good
            # copy of its medians in case a later scrape fails.
            d["cars"].pop(name, None)
            d.setdefault("csv_only", {})[name] = {"annual": annual_detail(all_sold)}
            log.append(f"{name}: CSV only")
            continue
        s_drv = annual_medians(driven)
        start = cfg.get("first_my")
        if ymn < 2 and s_all:
            start = max(start or 0, s_all[0]["year"])
        hist = to_hist(s_all, years, start)
        if not hist:
            log.append(f"{name}: no usable annual medians")
            continue

        # Every look-back from 1 to 10 years, ending now, for the return chart's
        # duration slider. The table's 5y/10y columns are the same w5/w10 entries,
        # so the slider at 5 or 10 IS the table.
        appr_n = windows(all_sold, LOOKBACKS, window_extra(all_sold, now))
        if cfg.get("mileage_adj"):            # same $ basis as hist (see below)
            appr_n = scale_windows(appr_n, cfg["mileage_adj"])
        appr = {k: appr_n[k] for k in ("w5", "w10") if k in appr_n}
        if "w5" not in appr and cfg.get("first_my"):
            # A model too new for a 5-yr window: the 5-yr column shows the longest
            # pooled window it has, labelled with its real span (the page flags a
            # span under 3 yrs as thin) rather than a blank or an invented 2021.
            longest = [k for k in appr_n if int(k[1:]) >= 2]
            if longest:
                k = max(longest, key=lambda k: int(k[1:]))
                w = dict(appr_n[k], fallback_from=k)
                if w["from_year"] < cfg["first_my"]:
                    w["from_label"] = str(cfg["first_my"])
                appr["w5"] = w
        base_cagr = (appr.get("w5") or {}).get("cagr_pct")
        r = max(-0.06, min(0.10, (base_cagr or 0) / 100.0))   # damp to a sane band
        fixed = cfg.get("cagr")                 # explicit scenario rates win
        if fixed:
            r = fixed["base"]
        if cfg.get("mileage_adj"):
            # Put the earlier years on the same 30k-mile-equivalent basis as the
            # headline value, so the charts show market movement, not a one-off
            # drop the year the value switched to the mileage-adjusted pool.
            hist = [None if v is None else round(v * cfg["mileage_adj"], 1) for v in hist]
        recent = floored_value(all_sold, cfg)
        if recent:
            hist[-1] = recent["value"]
        blend, forum = None, None
        if cfg.get("ask_haircut"):
            blend, forum = ask_blend(cfg, d["cars"].get(name, {}), hist[-1], log, name)
            if blend:
                hist[-1] = blend["value"]
                if recent:
                    # Keep recent.value == hist[-1], as for every other car: the
                    # asset tracker's sync_cvt.py reads today's point from it.
                    recent["pre_blend"] = recent["value"]
                    recent["value"] = blend["value"]
        v0 = hist[-1]

        car = d["cars"].get(name, {})
        car.update({
            "color": cfg["color"],
            "blurb": cfg["blurb"],
            "hist": hist,
            "proj": [round(v0 * (1 + r) ** i, 1) for i in range(len(pyears))],
            "maint": cfg["maint"],
            "cagr": ({k: round(v, 4) for k, v in fixed.items()} if fixed else
                     {"base": round(r, 4), "bull": round(r + 0.03, 4), "bear": round(r - 0.03, 4)}),
            # Raw BaT median for the evidence table; equals the value unless a
            # mileage adjustment was applied on top of it.
            "sold": round((recent or {}).get("raw", hist[-1])),
            "recent": recent,
            "src": "bat",
            "n_comps": len(all_sold),
            "appr": appr,
            "appr_n": appr_n,
            "annual": annual_detail(all_sold, min_n=ymn),
            "bat_url": cfg["url"],
        })
        if cfg.get("mileage_adj"):
            # Publish the per-year medians on the same 30k-mile basis as `hist`
            # (2026-11-08: the yearly line read $143.9k for 2023 while `annual`
            # said $175.5k raw); the raw BaT medians stay in annual_raw.
            car["annual_raw"] = car["annual"]
            a = cfg["mileage_adj"]
            car["annual"] = [dict(p, median=round(p["median"] * a, 1), lo=round(p["lo"] * a, 1),
                                  hi=round(p["hi"] * a, 1)) for p in car["annual_raw"]]
        else:
            car.pop("annual_raw", None)
        for k, v in (("value_blend", blend), ("forum", forum)):
            if v:
                car[k] = v
            elif k == "value_blend":
                car.pop(k, None)
        # A driven series also needs two usable years to form a window. The 550
        # has five 30k+ sales but only one year with n>=2, and an empty `appr`
        # is truthy in the page JS - it showed blank cells instead of falling
        # back to all comps with the dagger. Drop any stale block too, so a car
        # that loses its driven window falls back rather than keeping old numbers.
        drv_n = windows(driven, LOOKBACKS, window_extra(driven, now))
        drv_appr = {k: drv_n[k] for k in ("w5", "w10") if k in drv_n}
        if len(driven) >= 5 and drv_appr:
            car["driven"] = {
                "min_miles": DRIVEN_BAND[0],
                "max_miles": DRIVEN_BAND[1],
                "n_comps": len(driven),
                "latest": (recent_value(driven) or {}).get("value", round(s_drv[-1]["median"] / 1000.0, 1)),
                "appr": drv_appr,
                "appr_n": drv_n,
            }
        else:
            car.pop("driven", None)
        car.pop("appr_by_end", None)          # superseded by appr_n (2026-10-07)
        for k in ("first_my", "pin_plot", "mileage_adj", "note"):   # new-model extras
            if cfg.get(k):
                car[k] = cfg[k]
            else:
                car.pop(k, None)
        d["cars"][name] = car
        note = f"{name}: {len(all_sold)} comps"
        if car.get("driven"):
            note += f", {len(driven)} driven"
        if cfg.get("urls_ok"):
            note += " from " + ", ".join(u.rstrip("/").rsplit("/", 1)[-1] for u in cfg["urls_ok"])
        log.append(note)

    # Cars whose history stays on Cars.com but whose value now follows recent sales.
    for name, cfg in VALUE_ONLY_CARS.items():
        car = d["cars"].get(name)
        if not car:
            continue
        try:
            items, _ = fetch_all_completed(cfg["url"])
            sold = parse_sold(items, cfg["spec"])
            for s in sold:
                s["odo"] = odometer(s, cache, budget)
            recent = recent_value(recent_comps(sold, cfg))
        except Exception as e:                      # keep last-good on any failure
            log.append(f"{name}: recent sales FAILED ({type(e).__name__})")
            continue
        sales[name] = (sold, cfg)
        if recent:
            recent["min_miles"] = cfg.get("value_min_miles")
            car["hist"][-1] = recent["value"]
            car["proj"][0] = recent["value"]
            car["sold"] = round(recent["value"])
            car["recent"] = recent
            log.append(f"{name}: recent {recent['n']} sales -> ${recent['value']}k")

    try:
        apply_valuation(d, sales, now, log)
    except Exception as e:          # never let the estimator cost the run its data
        log.append(f"valuation: FAILED ({type(e).__name__}: {e}) - latest-sales medians kept")
    for name, (_, cfg) in sales.items():
        car = d["cars"].get(name)
        if car and not cfg.get("ask_haircut") and car.get("hist") and car.get("proj"):
            rebase_proj(car, len(pyears))

    for name, car in d["cars"].items():
        if name in PRODUCTION:
            car["production"] = PRODUCTION[name]
        else:
            car.pop("production", None)

    # A car whose scrape failed this run keeps its CSV column, rebuilt from the
    # per-year medians already in data.json. Without this a single BaT timeout
    # dropped the column and shifted every later car left - and the WEEKEND CAR
    # VERDICT sheet charts these columns by POSITION, so its series silently
    # repointed at the wrong car. Columns are always emitted in BAT_CARS order.
    csv_series = {}
    for name in BAT_CARS:
        if series_by_car.get(name):
            csv_series[name] = series_by_car[name]
        elif (d["cars"].get(name) or d.get("csv_only", {}).get(name) or {}).get("annual"):
            src = d["cars"].get(name) or d["csv_only"][name]
            csv_series[name] = [{"year": p["year"], "median": p["median"] * 1000}
                                for p in src["annual"]]
            log.append(f"{name}: CSV column kept from last-good data")

    with open(ODO_CACHE, "w") as f:
        json.dump(cache, f, indent=0, sort_keys=True)
    with open(FLAGS_CACHE, "w") as f:
        json.dump(flags, f, indent=0, sort_keys=True)
    fetched = ODO_FETCH_CAP - budget["left"]
    log.append(f"odometers: {len(cache)} cached, {fetched} fetched this run")

    d["cpi_by_year"] = {str(k): v for k, v in CPI_BY_YEAR.items()}
    ny, nc = write_csv(csv_series)
    log.append(f"{CSV_NAME}: {ny}y x {nc} cars")
    d["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    try:
        write_sales(d, sales, now, log)
    except Exception as e:          # the graph's file must never cost the run its data
        log.append(f"sales.json: FAILED ({type(e).__name__}: {e}) - last good file kept")
    d["bat_status"] = " | ".join(log)
    with open(DATA, "w") as f:
        json.dump(d, f, indent=1)
    print("\n".join(log))


if __name__ == "__main__":
    main()
