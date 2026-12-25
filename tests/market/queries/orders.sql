-- What the pages of the market show.

-- name: order_lines
-- not null: order_id, status, variant, quantity
-- optional: status
SELECT i.order_id, o.status, i.variant, i.quantity, o.user_id, u.first_name
FROM orders AS o
JOIN items AS i ON i.order_id = o.id
LEFT JOIN users AS u ON u.id = o.user_id
WHERE o.id = ANY(:orders)
  AND (:status::text IS NULL OR o.status = :status)
ORDER BY o.id, i.position;

-- name: variant_sales
-- not null: variant, sold
SELECT variant, sum(quantity)::bigint AS sold, max(price_amount) AS dearest
FROM items
WHERE variant NOT LIKE '%:x{%' /* :not_one */ AND quantity >= :at_least
GROUP BY variant
ORDER BY 1
LIMIT :rows
