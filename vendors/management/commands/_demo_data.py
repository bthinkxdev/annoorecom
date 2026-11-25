"""Static demo content for ``seed_demo_content``. Every store, brand and person here is invented."""

from __future__ import annotations

from decimal import Decimal as D

# slug -> (name, art kind, [(sub slug, sub name), ...], description)
CATEGORIES = {
    "fashion": ("Fashion", "fashion", [("mens-wear", "Men's Wear"), ("womens-wear", "Women's Wear"), ("fashion-accessories", "Accessories")],
                "Kanduras, abayas, scarves and everyday wear from UAE boutiques."),
    "electronics": ("Electronics", "electronics", [("mobiles-tablets", "Mobiles & Tablets"), ("audio-wearables", "Audio & Wearables"), ("computers-accessories", "Computers & Accessories")],
                    "Phones, audio, wearables and desk gear with local warranty."),
    "home-living": ("Home & Living", "home", [("decor-majlis", "Decor & Majlis"), ("kitchen-dining", "Kitchen & Dining"), ("bedding-bath", "Bedding & Bath")],
                    "Majlis pieces, tableware and soft furnishings for UAE homes."),
    "beauty": ("Beauty & Personal Care", "beauty", [("fragrance-oud", "Fragrance & Oud"), ("skin-hair", "Skin & Hair Care"), ("makeup", "Makeup")],
               "Oud, perfumes, skincare and makeup from regional beauty houses."),
    "groceries": ("Groceries", "groceries", [("dates-sweets", "Dates & Sweets"), ("coffee-tea", "Coffee & Tea"), ("pantry-staples", "Pantry Staples")],
                  "Fresh dates, Arabic coffee, honey and pantry essentials."),
    "kids-baby": ("Kids & Baby", "kids", [("toys-games", "Toys & Games"), ("baby-care", "Baby Care"), ("kids-fashion", "Kids Fashion")],
                  "Toys, nursery essentials and clothing for little ones."),
    "sports-fitness": ("Sports & Fitness", "sports", [("gym-training", "Gym & Training"), ("outdoor-camping", "Outdoor & Camping"), ("activewear", "Activewear")],
                       "Home-gym kit, desert camping gear and activewear."),
    "automotive": ("Automotive", "automotive", [("car-care", "Car Care"), ("car-accessories", "Car Accessories"), ("car-electronics", "Car Electronics")],
                   "Care products and accessories built for the UAE climate."),
}

# slug, store name, emirate, city, status, featured, delivery, prices_include_vat, initial_rating, description
VENDORS = [
    ("al-noor-fashion", "Al Noor Fashion", "Dubai", "Deira", "active", True, "12.00", True, "4.6", "Modest fashion and kanduras tailored in Dubai since 2009."),
    ("dubai-home-decor", "Dubai Home Decor", "Dubai", "Al Quoz", "active", True, "0.00", False, "4.4", "Majlis and home pieces from our Al Quoz showroom."),
    ("sharjah-beauty-hub", "Sharjah Beauty Hub", "Sharjah", "Al Majaz", "pending", False, "10.00", True, None, "Regional beauty brands, opening soon."),
    ("gulf-gadgets", "Gulf Gadgets", "Dubai", "Business Bay", "active", True, "15.00", True, "4.5", "Phones, audio and wearables with local warranty."),
    ("sharjah-tech-mart", "Sharjah Tech Mart", "Sharjah", "Industrial Area 4", "active", False, "8.00", False, "4.1", "Computer accessories and desk gear at honest prices."),
    ("desert-rose-beauty", "Desert Rose Beauty", "Dubai", "Jumeirah Lakes Towers", "active", True, "0.00", True, "4.7", "Oud, perfumes and skincare blended in small batches."),
    ("corniche-pantry", "Corniche Pantry", "Abu Dhabi", "Al Khalidiyah", "active", True, "0.00", True, "4.8", "Dates, Arabic coffee and pantry staples delivered fresh."),
    ("oasis-organics", "Oasis Organics", "Abu Dhabi", "Al Ain", "active", False, "11.00", True, "4.3", "Organic honey, oils and natural care from Al Ain farms."),
    ("little-falcon-kids", "Little Falcon Kids", "Abu Dhabi", "Khalifa City", "active", False, "14.00", True, "4.4", "Toys, nursery essentials and kids' wear."),
    ("marina-sports-co", "Marina Sports Co", "Dubai", "Dubai Marina", "active", False, "10.00", False, "4.2", "Gym, desert-camping and activewear for the active."),
    ("ajman-auto-zone", "Ajman Auto Zone", "Ajman", "Al Jurf", "active", False, "20.00", True, "4.0", "Car care and accessories built for the UAE heat."),
    ("rak-souq-crafts", "Ras Al Khaimah Souq Crafts", "Ras Al Khaimah", "Al Nakheel", "active", False, "18.00", True, "4.2", "Handmade crafts and tableware from RAK artisans."),
    ("majlis-furnishings", "Majlis Furnishings", "Sharjah", "Al Nahda", "suspended", False, "15.00", True, "3.9", "Seating and soft furnishings."),
]

# vendor slug, sub slug, name, brand, price, mrp (None = not discounted), stock, flags (F featured, B bestseller, N new),
# variants (type, [(name, price, stock)...]) or None, colour, blurb, specs
P = [
    # --- Al Noor Fashion
    ("al-noor-fashion", "mens-wear", "Premium Cotton Kandura", "Tarfa", "210.00", "260.00", 0, "FB", ("Size", [("52", "210.00", 14), ("54", "210.00", 18), ("56", "210.00", 12), ("58", "225.00", 7)]), "White", "Breathable cotton kandura with a clean collar and tassel.", [("Fabric", "100% cotton"), ("Care", "Machine wash cold")]),
    ("al-noor-fashion", "mens-wear", "Winter Wool Bisht", "Tarfa", "540.00", None, 0, "N", None, "Brown", "Hand-finished bisht with gold-thread trim for formal occasions.", [("Fabric", "Wool blend"), ("Lining", "Satin")]),
    ("al-noor-fashion", "mens-wear", "Linen Shirt - Sand", "Bayt Basics", "89.00", "119.00", 0, "B", ("Size", [("M", "89.00", 20), ("L", "89.00", 25), ("XL", "89.00", 15)]), "Beige", "Relaxed linen shirt that stays cool through August.", [("Fabric", "Linen"), ("Fit", "Regular")]),
    ("al-noor-fashion", "womens-wear", "Embroidered Black Abaya", "Zahra Atelier", "345.00", "420.00", 0, "FB", ("Size", [("52", "345.00", 10), ("54", "345.00", 12), ("56", "345.00", 9)]), "Black", "Open-front abaya with gold embroidery along the cuffs.", [("Fabric", "Crepe"), ("Length", "Full")]),
    ("al-noor-fashion", "womens-wear", "Everyday Jersey Hijab Pack of 3", "Zahra Atelier", "45.00", "60.00", 0, "B", ("Colour", [("Neutrals", "45.00", 40), ("Pastels", "45.00", 35), ("Darks", "45.00", 30)]), "Mixed", "Soft stretch jersey hijabs that stay in place all day.", [("Pack", "3 pieces"), ("Fabric", "Jersey")]),
    ("al-noor-fashion", "womens-wear", "Pleated Maxi Skirt", "Zahra Atelier", "129.00", None, 22, "N", None, "Navy", "Flowing pleated skirt that pairs with any tunic.", [("Fabric", "Chiffon"), ("Length", "Maxi")]),
    ("al-noor-fashion", "fashion-accessories", "Linen Scarf", "Bayt Basics", "55.00", None, 60, "", None, "Ivory", "Lightweight scarf in a soft natural linen.", [("Size", "180 x 70 cm")]),
    ("al-noor-fashion", "fashion-accessories", "Leather Prayer Bead Wallet", "Tarfa", "75.00", "99.00", 3, "", None, "Tan", "Slim wallet with a hidden card slot, finished in full-grain leather.", [("Material", "Leather")]),
    # --- Dubai Home Decor
    ("dubai-home-decor", "decor-majlis", "Arabic Coffee Dallah Set", "Falaj Home", "240.00", "300.00", 20, "FB", None, "Gold", "Brass dallah with six cups and a serving tray.", [("Pieces", "8"), ("Material", "Brass")]),
    ("dubai-home-decor", "decor-majlis", "Hand-painted Ceramic Vase", "Falaj Home", "95.00", None, 35, "N", ("Size", [("Small", "95.00", 14), ("Large", "145.00", 12)]), "Blue", "Hand-painted stoneware vase with a glossy glaze.", [("Material", "Stoneware")]),
    ("dubai-home-decor", "decor-majlis", "Mashrabiya Wall Panel", "Falaj Home", "320.00", "380.00", 11, "F", None, "Walnut", "Carved wooden panel inspired by traditional screens.", [("Size", "90 x 60 cm"), ("Wood", "Walnut veneer")]),
    ("dubai-home-decor", "decor-majlis", "Brass Incense Burner (Mabkhara)", "Falaj Home", "49.00", None, 40, "B", None, "Gold", "Compact mabkhara that suits oud chips and bakhoor.", [("Height", "14 cm")]),
    ("dubai-home-decor", "kitchen-dining", "Stoneware Dinner Set (24 pcs)", "Bayt Essentials", "289.00", "399.00", 14, "B", None, "White", "Service for six in a matte speckle glaze.", [("Pieces", "24"), ("Dishwasher safe", "Yes")]),
    ("dubai-home-decor", "kitchen-dining", "Arabic Tea Glasses Set of 6", "Bayt Essentials", "39.00", None, 55, "", None, "Clear", "Gold-rimmed glasses for karak and mint tea.", [("Capacity", "110 ml")]),
    ("dubai-home-decor", "bedding-bath", "Egyptian Cotton Towel Set", "Bayt Essentials", "119.00", "159.00", 30, "", ("Colour", [("White", "119.00", 14), ("Grey", "119.00", 9), ("Teal", "119.00", 7)]), "White", "Four towels in thick 600 GSM cotton.", [("GSM", "600"), ("Pieces", "4")]),
    ("dubai-home-decor", "bedding-bath", "Embroidered Duvet Cover Set", "Bayt Essentials", "199.00", None, 4, "", None, "Ivory", "Queen-size cotton set with subtle geometric embroidery.", [("Size", "Queen"), ("Thread count", "300")]),
    # --- Gulf Gadgets
    ("gulf-gadgets", "mobiles-tablets", "Najma X5 Smartphone", "Najma Tech", "1299.00", "1499.00", 0, "FB", ("Storage", [("128 GB", "1299.00", 25), ("256 GB", "1499.00", 18)]), "Black", "6.5-inch AMOLED phone with a 50 MP camera and 2-day battery.", [("Display", "6.5 in AMOLED"), ("Battery", "5000 mAh")]),
    ("gulf-gadgets", "mobiles-tablets", "Najma Tab 10 Tablet", "Najma Tech", "699.00", "799.00", 0, "N", ("Storage", [("64 GB", "699.00", 16), ("128 GB", "849.00", 10)]), "Grey", "10-inch tablet for streaming, study and travel.", [("Display", "10.1 in"), ("Battery", "7000 mAh")]),
    ("gulf-gadgets", "audio-wearables", "Qamar Wireless Earbuds", "Qamar Audio", "149.00", "229.00", 0, "FB", ("Colour", [("White", "149.00", 40), ("Black", "149.00", 52)]), "White", "ANC earbuds with 28 hours of playtime.", [("Battery", "28 h with case"), ("Water rating", "IPX4")]),
    ("gulf-gadgets", "audio-wearables", "Qamar Fit Smartwatch", "Qamar Audio", "199.00", None, 34, "N", ("Colour", [("Black", "199.00", 20), ("Rose", "199.00", 14)]), "Black", "AMOLED smartwatch with sleep and heart-rate tracking.", [("Battery", "10 days"), ("Water rating", "5 ATM")]),
    ("gulf-gadgets", "audio-wearables", "Portable Bluetooth Speaker", "Qamar Audio", "89.00", "129.00", 3, "", None, "Teal", "Pocket speaker with deep bass and a 12 hour battery.", [("Playtime", "12 h")]),
    ("gulf-gadgets", "computers-accessories", "Braided USB-C Cable 2 m", "Najma Tech", "29.00", None, 120, "B", None, "Black", "Fast-charge cable rated for 100 W.", [("Length", "2 m"), ("Power", "100 W")]),
    # --- Sharjah Tech Mart
    ("sharjah-tech-mart", "computers-accessories", "Wireless Ergonomic Mouse", "Najma Tech", "79.00", "99.00", 45, "", None, "Black", "Silent-click ergonomic mouse with a USB receiver.", [("DPI", "1600")]),
    ("sharjah-tech-mart", "computers-accessories", "Mechanical Keyboard 87-key", "Najma Tech", "239.00", "299.00", 18, "N", ("Switch", [("Red", "239.00", 9), ("Blue", "239.00", 9)]), "Black", "Compact tenkeyless board with hot-swap switches.", [("Layout", "87-key")]),
    ("sharjah-tech-mart", "computers-accessories", "Laptop Stand Aluminium", "Najma Tech", "69.00", None, 38, "B", None, "Silver", "Folding stand that lifts a laptop to eye level.", [("Material", "Aluminium")]),
    ("sharjah-tech-mart", "mobiles-tablets", "Tempered Glass Screen Protector 2-pack", "Najma Tech", "19.00", None, 200, "", None, "Clear", "Edge-to-edge glass with an installation tray.", [("Pack", "2")]),
    ("sharjah-tech-mart", "audio-wearables", "Wired Studio Headphones", "Qamar Audio", "129.00", "169.00", 21, "", None, "Black", "Closed-back headphones with a detachable cable.", [("Driver", "40 mm")]),
    # --- Desert Rose Beauty
    ("desert-rose-beauty", "fragrance-oud", "Royal Oud Eau de Parfum 50ml", "Rimal Beauty", "245.00", "320.00", 28, "FB", None, "Amber", "Warm oud with notes of saffron and sandalwood.", [("Volume", "50 ml"), ("Notes", "Oud, saffron, sandalwood")]),
    ("desert-rose-beauty", "fragrance-oud", "Bakhoor Chips Gift Box", "Rimal Beauty", "69.00", None, 50, "N", None, "Brown", "Six scents of bakhoor chips in a gift box.", [("Contents", "6 x 20 g")]),
    ("desert-rose-beauty", "fragrance-oud", "Rose Attar Roll-on 10ml", "Rimal Beauty", "39.00", "49.00", 60, "B", None, "Rose", "Alcohol-free rose attar in a pocket roll-on.", [("Volume", "10 ml")]),
    ("desert-rose-beauty", "skin-hair", "Argan & Date Seed Hair Oil", "Wahat Organics", "59.00", None, 4, "", None, "Gold", "Lightweight oil that tames frizz in humid weather.", [("Volume", "100 ml")]),
    ("desert-rose-beauty", "skin-hair", "Vitamin C Day Serum", "Rimal Beauty", "99.00", "139.00", 33, "F", None, "Orange", "Brightening serum with SPF-friendly texture.", [("Volume", "30 ml")]),
    ("desert-rose-beauty", "makeup", "Velvet Matte Lipstick", "Rimal Beauty", "45.00", None, 70, "N", ("Shade", [("Dune", "45.00", 24), ("Rosewood", "45.00", 24), ("Plum", "45.00", 22)]), "Rose", "Long-wear matte lipstick that does not dry out.", [("Finish", "Matte")]),
    ("desert-rose-beauty", "makeup", "Kohl Eyeliner Duo", "Rimal Beauty", "29.00", None, 90, "B", None, "Black", "Smudge-proof kohl in a twist-up pencil.", [("Pack", "2")]),
    # --- Corniche Pantry
    ("corniche-pantry", "dates-sweets", "Premium Khalas Dates 1kg", "Khalij Pantry", "49.00", "59.00", 120, "FB", ("Pack", [("500 g", "29.00", 70), ("1 kg", "49.00", 90), ("2 kg", "89.00", 40)]), "Brown", "Soft, caramel-like khalas dates from Al Ain farms.", [("Origin", "UAE"), ("Grade", "Premium")]),
    ("corniche-pantry", "dates-sweets", "Stuffed Dates Gift Box", "Khalij Pantry", "85.00", None, 46, "N", None, "Brown", "Dates stuffed with almonds and pistachios.", [("Pieces", "24")]),
    ("corniche-pantry", "dates-sweets", "Pistachio Baklava 500g", "Khalij Pantry", "59.00", "69.00", 38, "B", None, "Green", "Flaky layers with Iranian pistachio and light syrup.", [("Weight", "500 g")]),
    ("corniche-pantry", "coffee-tea", "Arabic Coffee with Cardamom 250g", "Khalij Pantry", "35.00", None, 90, "FB", None, "Brown", "Lightly roasted Arabic coffee with fresh cardamom.", [("Weight", "250 g"), ("Roast", "Light")]),
    ("corniche-pantry", "coffee-tea", "Karak Tea Mix Box of 20 Sachets", "Khalij Pantry", "24.00", None, 110, "", None, "Orange", "Instant karak with real spices.", [("Sachets", "20")]),
    ("corniche-pantry", "pantry-staples", "Extra Virgin Olive Oil 1L", "Wahat Organics", "58.00", "72.00", 64, "", None, "Green", "Cold-pressed olive oil for dressing and cooking.", [("Volume", "1 L")]),
    ("corniche-pantry", "pantry-staples", "Basmati Rice Aged 5kg", "Khalij Pantry", "42.00", None, 80, "B", None, "Ivory", "Extra-long aged basmati.", [("Weight", "5 kg")]),
    # --- Oasis Organics
    ("oasis-organics", "pantry-staples", "Sidr Honey 500g", "Wahat Organics", "129.00", "159.00", 26, "F", None, "Amber", "Raw sidr honey from the Hajar mountains.", [("Weight", "500 g")]),
    ("oasis-organics", "pantry-staples", "Organic Chia Seeds 500g", "Wahat Organics", "26.00", None, 75, "", None, "Black", "Certified organic chia seeds.", [("Weight", "500 g")]),
    ("oasis-organics", "skin-hair", "Shea & Honey Body Butter", "Wahat Organics", "48.00", None, 41, "N", None, "Cream", "Rich body butter for dry winter skin.", [("Volume", "250 ml")]),
    # --- Little Falcon Kids
    ("little-falcon-kids", "toys-games", "Wooden Building Blocks 100 pcs", "Mirjan Kids", "69.00", "89.00", 36, "FB", None, "Multi", "Smooth, non-toxic wooden blocks in a storage bag.", [("Pieces", "100"), ("Age", "3+")]),
    ("little-falcon-kids", "toys-games", "Arabic Alphabet Puzzle", "Mirjan Kids", "35.00", None, 52, "N", None, "Blue", "Floor puzzle that teaches the Arabic letters.", [("Pieces", "28"), ("Age", "3+")]),
    ("little-falcon-kids", "baby-care", "Organic Cotton Swaddle Set", "Hudhud Baby", "59.00", "75.00", 31, "", ("Colour", [("Sand", "59.00", 12), ("Mint", "59.00", 11)]), "Sand", "Three muslin swaddles that get softer with every wash.", [("Pack", "3"), ("Fabric", "Organic cotton")]),
    ("little-falcon-kids", "baby-care", "Gentle Baby Wash 400ml", "Hudhud Baby", "27.00", None, 85, "B", None, "White", "Tear-free wash with chamomile.", [("Volume", "400 ml")]),
    ("little-falcon-kids", "kids-fashion", "Boys Mini Kandura", "Tarfa", "79.00", "99.00", 0, "", ("Size", [("4Y", "79.00", 9), ("6Y", "79.00", 12), ("8Y", "85.00", 8)]), "White", "Soft cotton kandura for Eid and Fridays.", [("Fabric", "Cotton")]),
    ("little-falcon-kids", "kids-fashion", "Girls Embroidered Dress", "Zahra Atelier", "99.00", None, 17, "N", None, "Pink", "Cotton dress with traditional embroidery.", [("Age", "3-8 years")]),
    # --- Marina Sports Co
    ("marina-sports-co", "gym-training", "Adjustable Dumbbell Pair 20kg", "Marsa Sport", "329.00", "399.00", 12, "FB", None, "Black", "Space-saving adjustable dumbbells in 2 kg steps.", [("Max weight", "2 x 10 kg")]),
    ("marina-sports-co", "gym-training", "Non-slip Yoga Mat 6mm", "Marsa Sport", "55.00", "79.00", 64, "B", ("Colour", [("Teal", "55.00", 22), ("Navy", "55.00", 20), ("Rose", "55.00", 22)]), "Teal", "Cushioned mat with a grippy texture.", [("Thickness", "6 mm")]),
    ("marina-sports-co", "gym-training", "Resistance Bands Set", "Marsa Sport", "34.00", None, 80, "", None, "Multi", "Five bands from light to heavy with a carry bag.", [("Pieces", "5")]),
    ("marina-sports-co", "outdoor-camping", "4-Person Desert Tent", "Marsa Sport", "389.00", None, 8, "N", None, "Sand", "Wind-resistant dome tent for winter camping.", [("Capacity", "4 persons")]),
    ("marina-sports-co", "outdoor-camping", "Insulated Water Bottle 1L", "Marsa Sport", "45.00", None, 90, "", ("Colour", [("Steel", "45.00", 30), ("Teal", "45.00", 30), ("Black", "45.00", 30)]), "Steel", "Keeps drinks cold for 24 hours in the sun.", [("Volume", "1 L")]),
    ("marina-sports-co", "activewear", "Quick-dry Training T-shirt", "Marsa Sport", "49.00", "65.00", 0, "", ("Size", [("S", "49.00", 14), ("M", "49.00", 20), ("L", "49.00", 18), ("XL", "49.00", 10)]), "Navy", "Breathable tee that wicks sweat in August heat.", [("Fabric", "Polyester")]),
    # --- Ajman Auto Zone
    ("ajman-auto-zone", "car-care", "Ceramic Wax Spray 500ml", "Saqr Auto", "49.00", "65.00", 57, "B", None, "Blue", "Quick-detail wax that repels dust and water.", [("Volume", "500 ml")]),
    ("ajman-auto-zone", "car-care", "Microfibre Cloth Pack of 10", "Saqr Auto", "29.00", None, 140, "", None, "Yellow", "Lint-free cloths for paint, glass and trim.", [("Pack", "10")]),
    ("ajman-auto-zone", "car-accessories", "Windshield Sun Shade", "Saqr Auto", "35.00", None, 72, "F", ("Size", [("Standard", "35.00", 40), ("Large SUV", "45.00", 32)]), "Silver", "Reflective shade that keeps the cabin up to 15 degrees cooler.", [("Material", "Reflective foil")]),
    ("ajman-auto-zone", "car-accessories", "Memory-foam Seat Cushion", "Saqr Auto", "89.00", "119.00", 25, "N", None, "Black", "Ergonomic cushion for long drives.", [("Material", "Memory foam")]),
    ("ajman-auto-zone", "car-electronics", "Dash Cam 1080p with Night Vision", "Saqr Auto", "159.00", "199.00", 19, "F", None, "Black", "Wide-angle dash cam with loop recording.", [("Resolution", "1080p"), ("Angle", "140 degrees")]),
    ("ajman-auto-zone", "car-electronics", "Dual USB Car Charger", "Najma Tech", "22.00", None, 150, "", None, "Black", "Fast dual-port charger with a short-circuit guard.", [("Ports", "2")]),
    # --- RAK Souq Crafts
    ("rak-souq-crafts", "decor-majlis", "Hand-woven Palm Basket", "Dhow & Co", "65.00", None, 33, "N", None, "Natural", "Palm-leaf basket woven by RAK artisans.", [("Size", "30 cm")]),
    ("rak-souq-crafts", "fashion-accessories", "Silver-tone Khanjar Keychain", "Dhow & Co", "19.00", None, 100, "", None, "Silver", "Miniature khanjar keychain in a gift pouch.", [("Length", "9 cm")]),
    ("rak-souq-crafts", "kitchen-dining", "Olive Wood Serving Board", "Dhow & Co", "79.00", "99.00", 27, "", None, "Wood", "Hand-carved board for dates, cheese and bread.", [("Size", "40 x 22 cm")]),
    ("rak-souq-crafts", "decor-majlis", "Camel Leather Cushion Cover", "Dhow & Co", "59.00", None, 2, "", None, "Tan", "Cushion cover in soft camel leather.", [("Size", "45 x 45 cm")]),
    # --- Majlis Furnishings (suspended)
    ("majlis-furnishings", "decor-majlis", "Floor Majlis Cushion", "Falaj Home", "159.00", None, 20, "", None, "Burgundy", "Plush floor cushion.", [("Size", "70 x 70 cm")]),
    ("majlis-furnishings", "bedding-bath", "Velvet Throw Blanket", "Falaj Home", "99.00", None, 15, "", None, "Teal", "Soft velvet throw.", [("Size", "150 x 200 cm")]),
]

BRANDS = sorted({p[3] for p in P})

CUSTOMERS = [
    ("Fatima", "Al Mansoori", "fatima.mansoori@example.com", "+971501110001"),
    ("Omar", "Haddad", "omar.haddad@example.com", "+971501110002"),
    ("Mariam", "Al Shamsi", "mariam.shamsi@example.com", "+971501110003"),
    ("Yousef", "Khalil", "yousef.khalil@example.com", "+971501110004"),
    ("Aisha", "Al Nuaimi", "aisha.nuaimi@example.com", "+971501110005"),
    ("Rashid", "Al Ketbi", "rashid.ketbi@example.com", "+971501110006"),
    ("Layla", "Saeed", "layla.saeed@example.com", "+971501110007"),
    ("Hamad", "Al Zaabi", "hamad.zaabi@example.com", "+971501110008"),
]
ADDRESSES = [
    ("Home", "Villa 14, Street 21, Al Barsha 2", "Dubai", "Dubai"),
    ("Home", "Apartment 1203, Corniche Towers", "Abu Dhabi", "Abu Dhabi"),
    ("Home", "Building 7, Al Majaz Waterfront", "Sharjah", "Sharjah"),
    ("Office", "Office 405, Jumeirah Business Centre", "Dubai", "Dubai"),
    ("Home", "Flat 22, Al Nuaimiya Towers", "Ajman", "Ajman"),
    ("Home", "Villa 3, Al Hamra Village", "Ras Al Khaimah", "Ras Al Khaimah"),
    ("Home", "House 18, Al Jimi", "Al Ain", "Abu Dhabi"),
    ("Home", "Apartment 508, Marina Pinnacle", "Dubai", "Dubai"),
]

REVIEW_TEXT = {
    5: [("Excellent quality", "Exactly as described and arrived the next day. Very happy with this purchase."),
        ("Worth every dirham", "Great finish and value for money. I would order from this store again."),
        ("Love it", "Beautifully made and well packed. Highly recommended.")],
    4: [("Very good", "Good quality and quick delivery. Small packaging scuff but the product is perfect."),
        ("Happy with it", "Does the job well. A touch smaller than I expected but I like it."),
        ("Good value", "Solid product at a fair price.")],
    3: [("Okay for the price", "Decent, though not quite what I hoped for. Delivery was on time."),
        ("Average", "Fine for everyday use. The colour was slightly different from the photo.")],
}

COUPONS = [
    ("al-noor-fashion", "NOOR10", "percent", "10", "100.00", "50.00"),
    ("corniche-pantry", "DATES15", "percent", "15", "60.00", "30.00"),
    ("gulf-gadgets", "GADGET50", "fixed", "50", "500.00", None),
    ("desert-rose-beauty", "ROSE20", "percent", "20", "150.00", "60.00"),
]

HERO = ["Shop the best of the UAE", "Ramadan Majlis Essentials", "Free delivery on selected stores", "Sell on AnNoor"]

FAQS = [
    ("How long does delivery take?", "Most orders arrive within 1 to 3 working days across the UAE. Each store sets its own delivery charge, shown at checkout."),
    ("Can I pay cash on delivery?", "Yes. Cash on delivery is available on every order. Please keep the exact amount ready for the courier."),
    ("How do I track my order?", "Open My Orders from your account, or use the tracking link in your confirmation. Guests can track with the order reference."),
    ("What is the return policy?", "Unused items can be returned within 7 days of delivery. See the Returns policy for categories that are excluded."),
    ("How do I become a vendor?", "Choose Become a vendor, fill in your business details and our team will review your application within two working days."),
    ("Are prices inclusive of VAT?", "Each store states whether its prices include 5% VAT. The checkout summary always shows the VAT amount."),
]

BLOGS = [
    ("Five Majlis Decor Ideas for Ramadan", "Warm lighting, brass accents and a well-set coffee tray turn any living room into a majlis.",
     "Ramadan is a time for gathering, and the majlis is where it happens. Start with lighting: layered lanterns and warm bulbs create calm evenings.\n\nAdd brass accents such as a dallah set and a mabkhara, and keep a tray of dates and Arabic coffee ready for guests.\n\nFinish with soft floor cushions so everyone can settle in comfortably."),
    ("How to Choose the Right Oud", "A short guide to oud oil, chips and perfumes, and what to look for when you buy.",
     "Oud comes in three common forms: oil, chips and ready-made perfume. Oil is the most concentrated and best for layering.\n\nChips are burned as bakhoor and scent a room within minutes. Perfumes blend oud with other notes and are easiest for daily wear.\n\nBuy from stores that state the origin and the volume clearly."),
    ("Staying Cool: Gear for UAE Summers", "From sun shades to insulated bottles, the small things that make August bearable.",
     "A windshield sun shade can keep your cabin noticeably cooler, and an insulated bottle keeps water cold all afternoon.\n\nChoose breathable, quick-dry fabrics for workouts and light linen for the office. Keep a microfibre cloth in the car to wipe dust before it bakes on."),
]

PAGE = ("Corporate Orders", "corporate-orders",
        "Buying for an office, a hotel or an event? Many AnNoor stores offer bulk pricing and tax invoices with their TRN.\n\nSend your list through the Contact Us page and the relevant stores will reply with a quotation within one working day.")
